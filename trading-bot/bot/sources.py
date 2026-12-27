"""Read-only public market data. Unknown or missing data is never treated as safe."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .models import Safety, Snapshot

SOL = "So11111111111111111111111111111111111111112"
TRUSTED_QUOTES = {
    SOL,
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}
DEX = "https://api.dexscreener.com"
GECKO = "https://api.geckoterminal.com/api/v2/networks/solana"
GECKO_FEEDS = ("dexes/pumpswap/pools", "trending_pools", "dexes/pumpswap/pools?page=2", "pools")
RUG = "https://api.rugcheck.xyz/v1/tokens"


class SourceError(Exception):
    pass


def get_json(url, headers=None, tries=3, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "paper-bot/1.0", **(headers or {})})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            error = e
            if e.code != 429 and e.code < 500:
                break
        except (OSError, ValueError) as e:
            error = e
        if attempt + 1 < tries:
            wait = getattr(error, "headers", None) and error.headers.get("Retry-After")
            time.sleep(min(30, int(wait)) if wait and wait.isdigit() else 2 ** attempt)
    raise SourceError(f"{urllib.parse.urlsplit(url).netloc}: {error}")


def _num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def parse_pairs(pairs):
    best = {}
    for p in pairs or []:
        if (p.get("quoteToken") or {}).get("address") not in TRUSTED_QUOTES:
            continue
        base = p.get("baseToken") or {}
        txns = (p.get("txns") or {}).get("h1") or {}
        volume, change = p.get("volume") or {}, p.get("priceChange") or {}
        snap = Snapshot(
            mint=base.get("address", ""), symbol=str(base.get("symbol", "?"))[:20],
            price=_num(p.get("priceUsd")),
            liquidity=_num((p.get("liquidity") or {}).get("usd")),
            volume_h24=_num(volume.get("h24")), volume_h1=_num(volume.get("h1")),
            buys_h1=int(_num(txns.get("buys"))), sells_h1=int(_num(txns.get("sells"))),
            change_h1=_num(change.get("h1")), change_m5=_num(change.get("m5")),
            created_at=_num(p.get("pairCreatedAt")) / 1000,
            change_h6=_num(change.get("h6")), fdv=_num(p.get("fdv")),
            # Pump.fun mints normally end in "pump". Being on PumpSwap proves nothing:
            # anyone can open a pool there.
            is_pump=base.get("address", "").endswith("pump"),
            has_social=bool((p.get("info") or {}).get("socials")))
        if not snap.mint or snap.price <= 0 or snap.liquidity <= 0:
            continue
        if snap.mint not in best or snap.liquidity > best[snap.mint].liquidity:
            best[snap.mint] = snap
    return best


def parse_safety(report):
    """Raises KeyError/TypeError when a field we rely on is absent."""
    token = report["token"]
    pools = {m.get(k) for m in report.get("markets") or []
             for k in ("pubkey", "liquidityA", "liquidityB", "liquidityAAccount", "liquidityBAccount")
             if isinstance(m.get(k), str)}
    holders = [h for h in report["topHolders"]
               if h.get("address") not in pools and h.get("owner") not in pools]
    if not holders:
        raise KeyError("topHolders")
    return Safety(
        decimals=int(token["decimals"]),
        mint_authority=token["mintAuthority"] is not None,
        freeze_authority=token["freezeAuthority"] is not None,
        rugged=report["rugged"] is not False,
        top10_pct=sum(sorted((float(h["pct"]) for h in holders), reverse=True)[:10]),
        dangers=[r.get("name", "?") for r in report["risks"] or [] if r.get("level") == "danger"])


class LiveMarket:
    def __init__(self, cfg):
        self.cfg, self.turn = cfg, 0

    def discover(self, every_feed=False):
        """Returns (mints, errors); one failing feed does not hide the others.

        GeckoTerminal's free tier is tightly rate-limited, so feeds take turns.
        """
        found, errors = [], []
        try:
            found += [x.get("tokenAddress") for x in get_json(DEX + "/token-profiles/latest/v1")
                      if x.get("chainId") == "solana"]
        except SourceError as e:
            errors.append(str(e))
        feeds = GECKO_FEEDS if every_feed else (GECKO_FEEDS[self.turn % len(GECKO_FEEDS)],)
        self.turn += 1
        for feed in feeds:
            try:
                for pool in get_json(f"{GECKO}/{feed}").get("data") or []:
                    ident = pool["relationships"]["base_token"]["data"]["id"]
                    found.append(ident.removeprefix("solana_"))
            except (SourceError, KeyError, TypeError) as e:
                errors.append(f"geckoterminal {feed}: {e}")
        mints = [m for m in dict.fromkeys(found) if m and m.isalnum() and m not in TRUSTED_QUOTES]
        return mints, errors

    def snapshots(self, mints):
        out, mints = {}, list(mints)
        for i in range(0, len(mints), 30):
            out.update(parse_pairs(get_json(f"{DEX}/tokens/v1/solana/{','.join(mints[i:i + 30])}")))
        return {m: s for m, s in out.items() if m in mints}

    def safety(self, mint):
        try:
            return parse_safety(get_json(f"{RUG}/{mint}/report"))
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise SourceError(f"incomplete safety report: {e}") from e

    def sell_impact_pct(self, mint, tokens, decimals):
        """Price impact of selling, from a real route. Raises if there is none."""
        query = urllib.parse.urlencode({
            "inputMint": mint, "outputMint": SOL,
            "amount": int(tokens * 10 ** decimals), "slippageBps": 300})
        key = os.environ.get("JUPITER_API_KEY")
        quote = get_json(f"{self.cfg.jupiter_url}/quote?{query}", {"x-api-key": key} if key else None)
        try:
            if int(quote["outAmount"]) <= 0:
                raise SourceError("no sell route")
            return abs(float(quote["priceImpactPct"])) * 100
        except (KeyError, TypeError, ValueError) as e:
            raise SourceError(f"unreadable sell quote: {e}") from e
