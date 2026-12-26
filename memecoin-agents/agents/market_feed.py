"""MarketFeedAgent: the only agent that talks to the PumpPortal websocket.

It streams new tokens, trades on coins we watch, and trades of the wallets we copy,
and republishes them on the bus. PumpPortal asks clients to use ONE connection and
add subscriptions on it, which is what this agent does.
"""
import asyncio
import json
import logging
import os

import websockets

from .common import Bus

log = logging.getLogger("agents.feed")
WS_URL = "wss://pumpportal.fun/api/data"


class MarketFeedAgent:
    def __init__(self, bus: Bus, cfg: dict, own_wallet: str | None = None):
        self.bus, self.cfg = bus, cfg
        self.copy_wallets = set(cfg["copy"]["wallets"]) if cfg["sources"]["copy_trading"] else set()
        self.own_wallet = own_wallet
        self.watched: set[str] = set()
        self.ws = None
        self.has_key = bool(os.getenv("PUMPPORTAL_API_KEY"))
        self.commands = bus.subscribe("feed.cmd")   # {"watch": mint} / {"unwatch": mint}

    def _url(self):
        key = os.getenv("PUMPPORTAL_API_KEY")
        return f"{WS_URL}?api-key={key}" if key else WS_URL

    async def _send(self, payload):
        # trade streams need a funded API key; without one PumpPortal only answers with an error
        if payload["method"] != "subscribeNewToken" and not self.has_key:
            return
        if self.ws:
            await self.ws.send(json.dumps(payload))

    async def _subscribe_all(self):
        if self.cfg["sources"]["new_tokens"]:
            await self._send({"method": "subscribeNewToken"})
        accounts = list(self.copy_wallets | ({self.own_wallet} if self.own_wallet else set()))
        if accounts:
            await self._send({"method": "subscribeAccountTrade", "keys": accounts})
        if self.watched:
            await self._send({"method": "subscribeTokenTrade", "keys": list(self.watched)})

    async def _command_loop(self):
        while True:
            cmd = await self.commands.get()
            if "watch" in cmd and cmd["watch"] not in self.watched:
                self.watched.add(cmd["watch"])
                await self._send({"method": "subscribeTokenTrade", "keys": [cmd["watch"]]})
            elif "unwatch" in cmd and cmd["unwatch"] in self.watched:
                self.watched.discard(cmd["unwatch"])
                await self._send({"method": "unsubscribeTokenTrade", "keys": [cmd["unwatch"]]})

    def handle(self, msg: dict):
        """Route one websocket message onto the bus (also used by tests)."""
        if "txType" not in msg or "mint" not in msg:
            if msg.get("errors") or msg.get("message"):
                log.info("PumpPortal: %s", msg.get("errors") or msg.get("message"))
            return
        trader = msg.get("traderPublicKey")
        if msg["txType"] == "create":
            self.bus.publish("token.new", msg)
        else:
            self.bus.publish("token.trade", msg)
        if trader in self.copy_wallets and msg["txType"] in ("buy", "sell"):
            self.bus.publish("wallet.trade", msg)
        if self.own_wallet and trader == self.own_wallet:
            self.bus.publish("own.trade", msg)

    async def run(self):
        if not self.has_key:
            log.warning("PUMPPORTAL_API_KEY is not set: only new-token alerts are free. Trade streams "
                        "(volume analysis, copy trading, exits) need an API key with a funded linked wallet.")
        asyncio.create_task(self._command_loop())
        backoff = 2
        while True:
            try:
                async with websockets.connect(self._url(), ping_interval=20) as ws:
                    self.ws = ws
                    await self._subscribe_all()
                    log.info("connected to PumpPortal (watching %d coins, copying %d wallets)",
                             len(self.watched), len(self.copy_wallets))
                    backoff = 2
                    async for raw in ws:
                        try:
                            self.handle(json.loads(raw))
                        except Exception:
                            log.exception("bad message")
            except Exception as e:
                self.ws = None
                log.warning("websocket dropped (%s), reconnecting in %ss", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
