"""Execution: PaperExecutor simulates fills on the bonding curve; LiveExecutor sends real
transactions built by PumpPortal's local-transaction API and signed on YOUR machine
(the private key never leaves your computer)."""
import logging
import os

import httpx

log = logging.getLogger("agents.exec")
TRADE_LOCAL_URL = "https://pumpportal.fun/api/trade-local"


class PaperExecutor:
    def __init__(self, cfg: dict):
        self.balance = float(cfg["paper"]["starting_sol"])
        self.fee = cfg["execution"]["platform_fee_pct"] / 100
        self.public_key = None

    async def get_balance(self) -> float:
        return self.balance

    async def buy(self, token, sol: float) -> dict:
        """Constant-product fill: tokens_out = vT - k / (vS + sol_in)."""
        sol_in = sol * (1 - self.fee)
        k = token.v_sol * token.v_tokens
        tokens = token.v_tokens - k / (token.v_sol + sol_in)
        self.balance -= sol
        return {"tokens": tokens, "sol": sol, "sig": "paper"}

    async def sell(self, token, tokens: float, pct: float) -> dict:
        k = token.v_sol * token.v_tokens
        sol_out = (token.v_sol - k / (token.v_tokens + tokens)) * (1 - self.fee)
        self.balance += sol_out
        return {"tokens": tokens, "sol": sol_out, "sig": "paper"}


class LiveExecutor:
    def __init__(self, cfg: dict):
        from solders.keypair import Keypair
        key = os.getenv("WALLET_PRIVATE_KEY")
        if not key:
            raise SystemExit("WALLET_PRIVATE_KEY missing in .env (needed for live mode)")
        self.keypair = Keypair.from_base58_string(key)
        self.public_key = str(self.keypair.pubkey())
        self.rpc = os.getenv("RPC_URL", "https://api.mainnet-beta.solana.com")
        self.x = cfg["execution"]
        self.http = httpx.AsyncClient(timeout=20)

    async def get_balance(self) -> float:
        r = await self.http.post(self.rpc, json={"jsonrpc": "2.0", "id": 1, "method": "getBalance",
                                                 "params": [self.public_key]})
        return r.json()["result"]["value"] / 1e9

    async def _trade(self, action: str, mint: str, amount, in_sol: bool) -> str:
        from solders.commitment_config import CommitmentLevel
        from solders.rpc.config import RpcSendTransactionConfig
        from solders.rpc.requests import SendVersionedTransaction
        from solders.transaction import VersionedTransaction

        r = await self.http.post(TRADE_LOCAL_URL, data={
            "publicKey": self.public_key, "action": action, "mint": mint, "amount": amount,
            "denominatedInSol": "true" if in_sol else "false",
            "slippage": self.x["slippage_pct"], "priorityFee": self.x["priority_fee_sol"],
            "pool": self.x["pool"]})
        if r.status_code != 200:
            raise RuntimeError(f"PumpPortal {r.status_code}: {r.text[:200]}")
        unsigned = VersionedTransaction.from_bytes(r.content)
        tx = VersionedTransaction(unsigned.message, [self.keypair])
        payload = SendVersionedTransaction(tx, RpcSendTransactionConfig(preflight_commitment=CommitmentLevel.Confirmed))
        resp = (await self.http.post(self.rpc, headers={"Content-Type": "application/json"},
                                     content=payload.to_json())).json()
        if "error" in resp:
            raise RuntimeError(f"RPC error: {resp['error']}")
        return resp["result"]

    async def buy(self, token, sol: float) -> dict:
        sig = await self._trade("buy", token.mint, sol, in_sol=True)
        # exact token amount arrives later through our own wallet's trade event
        est = PaperExecutor.__new__(PaperExecutor)
        est.fee, est.balance = self.x["platform_fee_pct"] / 100, 0
        guess = await est.buy(token, sol)
        return {"tokens": guess["tokens"], "sol": sol, "sig": sig}

    async def sell(self, token, tokens: float, pct: float) -> dict:
        sig = await self._trade("sell", token.mint, f"{int(round(pct))}%", in_sol=False)
        k = token.v_sol * token.v_tokens
        est_sol = (token.v_sol - k / (token.v_tokens + tokens)) * (1 - self.x["platform_fee_pct"] / 100)
        return {"tokens": tokens, "sol": est_sol, "sig": sig}
