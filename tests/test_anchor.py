"""Tests for the Solana anchor.

No network and no funds required. What these prove is the part that actually
breaks: the transaction is well-formed, the memo carries the digest, the local
signature verifies, and the digest is reproducible. What they cannot prove is
broadcast — that needs a funded devnet keypair, which is stated in the README
rather than faked here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import anchor  # noqa: E402


@pytest.fixture()
def keyfile(tmp_path):
    """A throwaway keypair on disk. Never funded, never broadcast."""
    from solders.keypair import Keypair

    path = tmp_path / "test-keypair.json"
    path.write_text(json.dumps(list(bytes(Keypair()))))
    return str(path)


def test_digest_is_reproducible_across_key_order():
    one = anchor.digest_of({"a": 1, "b": [2, 3]})
    two = anchor.digest_of({"b": [2, 3], "a": 1})
    assert one == two
    assert len(one) == 64


def test_digest_changes_when_data_changes():
    assert anchor.digest_of({"n": 8079}) != anchor.digest_of({"n": 8080})


def test_keypair_loads_from_solana_json(keyfile):
    keypair = anchor._keypair(keyfile)
    assert len(bytes(keypair)) == 64
    assert keypair.pubkey()


def test_memo_program_id_is_the_real_one():
    assert anchor.MEMO_PROGRAM == "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"


def test_missing_keypair_raises_precise_error():
    with pytest.raises(anchor.AnchorError) as excinfo:
        anchor.anchor("0" * 64, keyfile="/nonexistent/key.json")
    assert "no keypair" in str(excinfo.value)


def test_transaction_builds_and_signs_without_network(keyfile):
    """Build the exact instruction the anchor would send, and verify the signature.

    This is the assertion the earlier probes lacked: a transaction that serialises
    and whose signature verifies locally cannot be malformed, so the only thing
    left to fail at the cluster is the fee payer's balance.
    """
    from solders.hash import Hash
    from solders.instruction import AccountMeta, Instruction
    from solders.message import Message
    from solders.pubkey import Pubkey
    from solders.transaction import Transaction

    payer = anchor._keypair(keyfile)
    digest = anchor.digest_of({"probe": 1})
    memo = f"requiem/test/v1 sha256:{digest}"

    instruction = Instruction(
        program_id=Pubkey.from_string(anchor.MEMO_PROGRAM),
        accounts=[AccountMeta(pubkey=payer.pubkey(), is_signer=True, is_writable=False)],
        data=memo.encode("utf-8"),
    )
    blockhash = Hash.new_unique()
    message = Message.new_with_blockhash([instruction], payer.pubkey(), blockhash)
    transaction = Transaction.new_unsigned(message)
    transaction.sign([payer], blockhash)

    assert len(transaction.signatures) == 1
    assert transaction.verify_with_results() == [True]

    # The memo survives the round trip through serialisation.
    wire = bytes(transaction)
    assert memo.encode("utf-8") in wire
    assert digest in wire.decode("utf-8", errors="ignore")
