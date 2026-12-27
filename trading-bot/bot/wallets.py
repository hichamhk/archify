"""Named groups of wallets to follow, and a tracker for their swaps. Read-only."""
import json
import os
import re
import time

from .sources import SOL, SourceError, TRUSTED_QUOTES, get_json

LAMPORTS = 1e9
MIN_SOL = 0.005      # below this, a SOL change is only fees or account rent
MIN_STABLE = 0.5
PAGE = 25


class Book:
    """Wallet groups in one JSON file: {group: {address: label}}."""

    def __init__(self, path):
        self.path = path
        try:
            with open(path, encoding="utf-8") as f:
                self.groups = json.load(f)
        except FileNotFoundError:
            self.groups = {}

    def add(self, group, wallets):
        members = self.groups.setdefault(group, {})
        new = len(set(wallets) - set(members))
        members.update(wallets)
        write_json(self.path, self.groups)
        return new

    def members(self, group=None):
        chosen = [self.groups[group]] if group else self.groups.values()
        return {address: label for g in chosen for address, label in g.items()}


ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def is_address(text):
    """A Solana address is base58 for exactly 32 bytes."""
    if not 32 <= len(text) <= 44 or any(c not in ALPHABET for c in text):
        return False
    n = 0
    for c in text:
        n = n * 58 + ALPHABET.index(c)
    zeros = len(text) - len(text.lstrip("1"))
    return zeros + (n.bit_length() + 7) // 8 == 32


def parse_wallets(text):
    """Finds addresses in pasted text, CSV or links; other text on the line is the label."""
    out = {}
    for line in text.splitlines():
        for address in filter(is_address, re.findall(r"[A-Za-z0-9]+", line)):
            label = re.sub(r"https?://\S+", " ", line).replace(address, " ")
            label = " ".join(re.sub(r"[,;|\t\"]+", " ", label).split())[:30]
            out[address] = label or address[:4] + "…" + address[-4:]
    return out


def write_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def parse_swaps(tx, wallet):
    """[(side, mint, tokens, amount paid or received, currency)] for one transaction."""
    meta = (tx or {}).get("meta")
    if not meta or meta.get("err"):
        return []
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in tx["transaction"]["message"]["accountKeys"]]
    change = {}
    for sign, field in ((-1, "preTokenBalances"), (1, "postTokenBalances")):
        for b in meta.get(field) or []:
            if b.get("owner") == wallet:
                amount = float(b["uiTokenAmount"].get("uiAmountString") or 0)
                change[b["mint"]] = change.get(b["mint"], 0) + sign * amount
    sol = change.pop(SOL, 0)
    if wallet in keys:
        i = keys.index(wallet)
        sol += (meta["postBalances"][i] - meta["preBalances"][i] + (meta["fee"] if i == 0 else 0)) / LAMPORTS
    stable = sum(change.pop(m, 0) for m in TRUSTED_QUOTES)
    money, unit, least = (stable, "USD", MIN_STABLE) if abs(stable) >= MIN_STABLE else (sol, "SOL", MIN_SOL)
    if abs(money) < least:
        return []  # a transfer or airdrop, not a trade
    moved = {m: d for m, d in change.items() if abs(d) > 1e-9 and (d > 0) == (money < 0)}
    return [("buy" if d > 0 else "sell", m, abs(d), abs(money), unit) for m, d in moved.items()]


class Tracker:
    def __init__(self, cfg, wallets, log=print, call=None):
        self.cfg, self.wallets, self.log = cfg, wallets, log
        self.call = call or self.rpc
        self.seen_path = os.path.join(cfg.data_dir, "wallets_seen.json")
        self.trades_path = os.path.join(cfg.data_dir, "wallet_trades.jsonl")
        try:
            with open(self.seen_path, encoding="utf-8") as f:
                self.seen = json.load(f)
        except FileNotFoundError:
            self.seen = {}

    def rpc(self, method, params):
        time.sleep(self.cfg.rpc_pause_seconds)  # public nodes are rate-limited
        url = os.environ.get("SOLANA_RPC_URL") or self.cfg.rpc_url
        reply = get_json(url, body={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        if "error" in reply:
            raise SourceError(f"rpc {method}: {reply['error'].get('message')}")
        return reply.get("result")

    def poll(self):
        """One pass over every wallet. The first pass only records a starting point."""
        found, failed = [], 0
        for wallet, label in self.wallets.items():
            try:
                found += self.check(wallet, label)
            except SourceError as e:
                failed += 1
                error = e
        if failed:
            self.log(f"{failed} of {len(self.wallets)} wallets not read this pass ({error})")
        write_json(self.seen_path, self.seen)
        return found

    def check(self, wallet, label):
        options = {"limit": PAGE, "commitment": "confirmed"}
        last = self.seen.get(wallet)
        if last:
            options["until"] = last
        entries = self.call("getSignaturesForAddress", [wallet, options]) or []
        if wallet not in self.seen:
            self.seen[wallet] = entries[0]["signature"] if entries else ""
            return []
        if len(entries) == PAGE:
            self.log(f"{label}: very active, some older trades were skipped")
        trades = []
        for entry in reversed(entries):
            if not entry.get("err"):
                tx = self.call("getTransaction", [entry["signature"], {
                    "encoding": "jsonParsed", "commitment": "confirmed",
                    "maxSupportedTransactionVersion": 1}])
                if tx is None:
                    break  # not available yet: retry from here next pass
                for side, mint, tokens, amount, unit in parse_swaps(tx, wallet):
                    trade = {"t": entry.get("blockTime") or int(time.time()), "wallet": wallet,
                             "label": label, "side": side, "mint": mint, "tokens": tokens,
                             "amount": round(amount, 4), "unit": unit, "sig": entry["signature"]}
                    self.record(trade)
                    trades.append(trade)
            self.seen[wallet] = entry["signature"]
        return trades

    def record(self, t):
        os.makedirs(self.cfg.data_dir, exist_ok=True)
        with open(self.trades_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
        stamp = time.strftime("%m-%d %H:%M", time.gmtime(t["t"]))
        self.log(f"{stamp} {t['side'].upper():<4} {t['label']:<20} {t['amount']:>10} {t['unit']}  {t['mint']}")


def popular(path, now, hours=24):
    """[(mint, buyers, sellers)] by number of distinct wallets."""
    sides = {}
    try:
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        rows = []
    for r in rows:
        if now - r["t"] <= hours * 3600:
            sides.setdefault(r["mint"], {"buy": set(), "sell": set()})[r["side"]].add(r["wallet"])
    ranked = [(m, len(s["buy"]), len(s["sell"])) for m, s in sides.items()]
    return sorted(ranked, key=lambda x: -x[1])
