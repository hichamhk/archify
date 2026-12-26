"""Trend-following strategy: EMA crossover filtered by EMA200 trend and RSI, ATR-based stops."""
from dataclasses import dataclass
from typing import Optional

import pandas as pd

from .indicators import atr, ema, rsi


@dataclass
class Signal:
    side: str          # "long" or "short"
    entry: float
    stop: float
    take_profit: float
    reason: str


class EmaTrendStrategy:
    def __init__(self, cfg: dict):
        self.c = cfg

    @property
    def warmup(self) -> int:
        return max(self.c["ema_trend"], self.c["ema_slow"]) + 5

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["ema_fast"] = ema(df["close"], self.c["ema_fast"])
        df["ema_slow"] = ema(df["close"], self.c["ema_slow"])
        df["ema_trend"] = ema(df["close"], self.c["ema_trend"])
        df["rsi"] = rsi(df["close"], self.c["rsi_period"])
        df["atr"] = atr(df, self.c["atr_period"])
        return df

    def signal_at(self, df: pd.DataFrame, i: int) -> Optional[Signal]:
        """Evaluate signal on CLOSED candle i (df must be prepared)."""
        if i < self.warmup or i < 1:
            return None
        row, prev = df.iloc[i], df.iloc[i - 1]
        crossed_up = prev["ema_fast"] <= prev["ema_slow"] and row["ema_fast"] > row["ema_slow"]
        crossed_down = prev["ema_fast"] >= prev["ema_slow"] and row["ema_fast"] < row["ema_slow"]
        price, a = float(row["close"]), float(row["atr"])
        if a <= 0:
            return None
        risk = a * self.c["atr_stop_mult"]
        rr = self.c["reward_risk"]

        if crossed_up and price > row["ema_trend"] and row["rsi"] < self.c["rsi_long_max"]:
            return Signal("long", price, price - risk, price + risk * rr,
                          f"EMA cross up, above EMA{self.c['ema_trend']}, RSI={row['rsi']:.1f}")
        if crossed_down and price < row["ema_trend"] and row["rsi"] > self.c["rsi_short_min"]:
            return Signal("short", price, price + risk, price - risk * rr,
                          f"EMA cross down, below EMA{self.c['ema_trend']}, RSI={row['rsi']:.1f}")
        return None
