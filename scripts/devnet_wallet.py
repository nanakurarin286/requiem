#!/usr/bin/env python3
"""Create a devnet keypair for anchoring, and top it up from the faucet.

Kept as a script (not an inline heredoc) so it can be run and re-run by anyone
reviewing this repo, and so the keypair lands in the standard Solana location
with correct permissions rather than somewhere ad hoc.

Usage:
    python scripts/devnet_wallet.py            # create if absent, report balance
    python scripts/devnet_wallet.py --airdrop  # also request 1 SOL from devnet
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from solders.keypair import Keypair  # noqa: E402

RPC = os.environ.get("SOLANA_RPC_URL", "https://api.devnet.solana.com")
KEY_PATH = Path.home() / ".config" / "solana" / "requiem-devnet.json"


def rpc(method: str, params: list, timeout: int = 45) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    request = urllib.request.Request(
        RPC, data=body.encode(), headers={"content-type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return {"error": {"message": f"HTTP {exc.code}: {exc.read().decode()[:200]}"}}
    except Exception as exc:  # noqa: BLE001
        return {"error": {"message": str(exc)}}


def ensure_keypair() -> Keypair:
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not KEY_PATH.exists():
        keypair = Keypair()
        KEY_PATH.write_text(json.dumps(list(bytes(keypair))))
        KEY_PATH.chmod(0o600)
        print(f"created {KEY_PATH}")
    keypair = Keypair.from_bytes(bytes(json.loads(KEY_PATH.read_text())))
    return keypair


def balance(pubkey: str) -> float | None:
    result = rpc("getBalance", [pubkey])
    if "error" in result:
        print(f"balance error: {result['error'].get('message')}")
        return None
    return result.get("result", {}).get("value", 0) / 1_000_000_000


def airdrop(pubkey: str, sol: float = 1.0) -> str | None:
    result = rpc("requestAirdrop", [pubkey, int(sol * 1_000_000_000)])
    if "error" in result:
        # 429 and faucet exhaustion are the normal failure modes on devnet.
        print(f"airdrop failed: {result['error'].get('message')}")
        return None
    return result.get("result")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--airdrop", action="store_true")
    parser.add_argument("--sol", type=float, default=1.0)
    args = parser.parse_args()

    keypair = ensure_keypair()
    pubkey = str(keypair.pubkey())
    print(f"pubkey  {pubkey}")
    print(f"rpc     {RPC}")

    current = balance(pubkey)
    print(f"balance {current} SOL" if current is not None else "balance unknown")

    if args.airdrop and (current or 0) < 0.01:
        signature = airdrop(pubkey, args.sol)
        if signature:
            print(f"airdrop requested: {signature}")
            print("confirm at https://explorer.solana.com/tx/"
                  f"{signature}?cluster=devnet")
            print(f"balance now: {balance(pubkey)} SOL")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
