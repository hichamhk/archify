"""Exchange access via ccxt + paper/live brokers."""
import json
import logging
import os
import time

import ccxt
import pandas as pd

log = logging.getLogger("bot")


def make_exchange(name: str, mode: str) -> ccxt.Exchange:
    params = {"enableRateLimit": True, "options": {"defaultType": "future"}}
    if mode in ("demo", "live"):
        params["apiKey"] = os.getenv("API_KEY")
        params["secret"] = os.getenv("API_SECRET")
        if not params["apiKey"] or not params["secret"]:
            raise SystemExit("API_KEY / API_SECRET missing in .env")
    ex = getattr(ccxt, name)(params)
    if mode == "demo":
        if hasattr(ex, "enable_demo_trading"):
            ex.enable_demo_trading(True)
        else:
            ex.set_sandbox_mode(True)
    return ex


def fetch_ohlcv(ex: ccxt.Exchange, symbol: str, timeframe: str, limit: int = 500,
                since: int | None = None) -> pd.DataFrame:
    rows = ex.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["ts"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df


def fetch_history(ex: ccxt.Exchange, symbol: str, timeframe: str, days: int) -> pd.DataFrame:
    """Paginate to get `days` of candles."""
    tf_ms = ex.parse_timeframe(timeframe) * 1000
    since = ex.milliseconds() - days * 86_400_000
    frames = []
    while since < ex.milliseconds() - tf_ms:
        df = fetch_ohlcv(ex, symbol, timeframe, limit=1000, since=since)
        if df.empty:
            break
        frames.append(df)
        since = int(df["ts"].iloc[-1].timestamp() * 1000) + tf_ms
        time.sleep(ex.rateLimit / 1000)
    return pd.concat(frames).drop_duplicates("ts").reset_index(drop=True) if frames else pd.DataFrame()


class PaperBroker:
    """Simulated futures account. Uses live prices, fills at market, tracks SL/TP locally."""

    def __init__(self, balance: float, fee_pct: float, leverage: int, state_file="state.json"):
        self.state_file, self.fee = state_file, fee_pct / 100
        self.leverage = leverage
        self.state = {"balance": balance, "positions": {}, "history": []}
        if os.path.exists(state_file):
            with open(state_file) as f:
                self.state = json.load(f)

    def _save(self):
        with open(self.state_file, "w") as f:
            json.dump(self.state, f, indent=2, default=str)

    def equity(self, prices: dict | None = None) -> float:
        eq = self.state["balance"]
        for sym, p in self.state["positions"].items():
            if prices and sym in prices:
                d = 1 if p["side"] == "long" else -1
                eq += d * (prices[sym] - p["entry"]) * p["qty"]
        return eq

    def positions(self) -> dict:
        return self.state["positions"]

    def open(self, symbol, sig, qty):
        self.state["balance"] -= sig.entry * qty * self.fee
        self.state["positions"][symbol] = {"side": sig.side, "qty": qty, "entry": sig.entry,
                                           "stop": sig.stop, "tp": sig.take_profit}
        self._save()

    def check_exits(self, symbol, high, low):
        """Return (exit_price, reason, pnl) and close the position if SL/TP touched."""
        p = self.state["positions"].get(symbol)
        if not p:
            return None
        long_ = p["side"] == "long"
        hit_stop = low <= p["stop"] if long_ else high >= p["stop"]
        hit_tp = high >= p["tp"] if long_ else low <= p["tp"]
        if not (hit_stop or hit_tp):
            return None
        price, reason = (p["stop"], "stop") if hit_stop else (p["tp"], "take_profit")  # pessimistic
        pnl = ((price - p["entry"]) if long_ else (p["entry"] - price)) * p["qty"]
        pnl -= price * p["qty"] * self.fee
        self.state["balance"] += pnl
        self.state["history"].append({**p, "symbol": symbol, "exit": price, "pnl": pnl, "reason": reason,
                                      "closed_at": pd.Timestamp.now("UTC").isoformat()})
        del self.state["positions"][symbol]
        self._save()
        return price, reason, pnl


class LiveBroker:
    """Real exchange orders (demo or live). SL/TP are placed as reduce-only orders on the exchange,
    so they stay active even if the bot crashes."""

    def __init__(self, ex: ccxt.Exchange, leverage: int, margin_mode: str):
        self.ex, self.leverage, self.margin_mode = ex, leverage, margin_mode
        self.ex.load_markets()
        self._configured = set()

    def _configure(self, symbol):
        if symbol in self._configured:
            return
        for fn, arg in ((self.ex.set_margin_mode, self.margin_mode), (self.ex.set_leverage, self.leverage)):
            try:
                fn(arg, symbol)
            except Exception as e:  # already set / not supported -> fine
                log.debug("%s %s: %s", fn.__name__, symbol, e)
        self._configured.add(symbol)

    def equity(self, prices=None) -> float:
        bal = self.ex.fetch_balance()
        usdt = bal.get("USDT", {})
        info = bal.get("info", {})
        return float(info.get("totalMarginBalance") or usdt.get("total") or 0)

    def positions(self) -> dict:
        out = {}
        for p in self.ex.fetch_positions():
            qty = float(p.get("contracts") or 0)
            if qty:
                out[p["symbol"]] = {"side": p["side"], "qty": qty, "entry": float(p["entryPrice"] or 0)}
        return out

    def open(self, symbol, sig, qty):
        self._configure(symbol)
        qty = float(self.ex.amount_to_precision(symbol, qty))
        market = self.ex.market(symbol)
        min_qty = (market.get("limits", {}).get("amount", {}) or {}).get("min") or 0
        if qty <= 0 or qty < min_qty:
            raise ValueError(f"qty {qty} below exchange minimum {min_qty}")
        side = "buy" if sig.side == "long" else "sell"
        close_side = "sell" if side == "buy" else "buy"
        self.ex.create_order(symbol, "market", side, qty)
        stop = float(self.ex.price_to_precision(symbol, sig.stop))
        tp = float(self.ex.price_to_precision(symbol, sig.take_profit))
        # ccxt unified params -> mapped to the exchange's native stop / take-profit order types
        try:
            self.ex.create_order(symbol, "market", close_side, qty, None,
                                 {"stopLossPrice": stop, "reduceOnly": True})
            self.ex.create_order(symbol, "market", close_side, qty, None,
                                 {"takeProfitPrice": tp, "reduceOnly": True})
        except Exception:
            # Never leave a naked position: close it if protection could not be placed
            log.exception("failed to place SL/TP, closing position for safety")
            self.ex.create_order(symbol, "market", close_side, qty, None, {"reduceOnly": True})
            raise

    def cleanup_orphan_orders(self, open_symbols: set, symbols: list):
        """Cancel leftover SL/TP orders on symbols that no longer have a position."""
        for s in symbols:
            if s not in open_symbols:
                try:
                    if self.ex.fetch_open_orders(s):
                        self.ex.cancel_all_orders(s)
                        log.info("cancelled leftover orders on %s", s)
                except Exception as e:
                    log.warning("cleanup %s: %s", s, e)
