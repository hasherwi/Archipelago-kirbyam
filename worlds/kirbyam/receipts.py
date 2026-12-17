"""Local receipt evidence, never a substitute for native-save ownership.

A write-ahead pending receipt is deliberately ambiguous after process loss.
Only an observed ACK or an explicit user resolution can complete it.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from collections.abc import Sequence
from typing import Any

from .data import data
from .rom_profile import DEFAULT_ROM_PROFILE

# Native receipt behavior is catalog metadata, independent of AP classification.
TRANSIENT_ITEM_IDS = frozenset(item.item_id for item in data.items.values() if item.transient_receipt)

CANDY_ITEM_ID = data.item_key_to_id["INVINCIBILITY_CANDY"]
# 9 excluded boss/special rooms: room 801 plus retail gUnk_0835105C[1:9]; patch construction verifies this table.
CANDY_EXCLUDED_ROOMS = frozenset((801, 324, 710, 417, 822, 219, 516, 738, 129))

NARCOLEPSY_ITEM_ID = data.item_key_to_id["TRAP_NARCOLEPSY"]
NARCOLEPSY_ITEM_NAME = data.items[NARCOLEPSY_ITEM_ID].label
NARCOLEPSY_ROM_MARKER_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("narcolepsy_info")
NARCOLEPSY_ROM_MARKER = b"APN1"


def candy_delivery_ready(room: int, task: int, flags: int, hp: int) -> bool:
    """Wait until the native effect can start, without replacing active Candy."""
    return (0 <= room <= 899 and room not in CANDY_EXCLUDED_ROOMS
            and 0x03000000 <= task < 0x03008000 and task % 4 == 0
            and hp > 0 and not flags & 0x40)


def receipt_key(items: Sequence[Any], index: int) -> str:
    """Build a canonical JSON receipt key ``[item,location,player,occurrence]`` for *items[index]*."""
    def identity(item: Any) -> tuple[int, int, int] | None:
        try:
            return (int(item.item), int(item.location), int(item.player))
        except (TypeError, ValueError, AttributeError):
            return None

    try:
        current = identity(items[index])
    except IndexError:
        current = None
    if current is None:
        raise ValueError("Receipt lacks an item/location/player identity")
    occurrence = sum(identity(old) == current for old in items[:index])
    return json.dumps((*current, occurrence), separators=(",", ":"))


def scope_key(seed: str, rom_auth: bytes, team: int, slot: int) -> str:
    """Return the SHA-256 scope identifier binding a receipt journal to one seed, ROM, team, and slot."""
    # Store only a digest, never ROM authentication material.
    return hashlib.sha256(json.dumps(
        [seed, rom_auth.hex(), team, slot], separators=(",", ":")
    ).encode()).hexdigest()


class ReceiptJournal:
    """SQLite write-ahead journal tracking transient item receipt delivery states."""

    def __init__(self, path: str, scope: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.scope = scope
        self.db = sqlite3.connect(path, timeout=1)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS receipts "
                        "(scope TEXT, receipt TEXT, state TEXT NOT NULL, notified INTEGER NOT NULL, "
                        "PRIMARY KEY(scope, receipt), CHECK(state IN ('pending', 'acked')))")
        self.db.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self.db.close()

    def pending(self) -> list[str]:
        """Return all pending (unacknowledged) receipt keys for this scope."""
        return [row[0] for row in self.db.execute(
            "SELECT receipt FROM receipts WHERE scope=? AND state='pending' ORDER BY receipt", (self.scope,))]

    def acknowledged(self, receipt: str) -> bool:
        """Return True if *receipt* has already been acknowledged in this scope."""
        row = self.db.execute("SELECT state FROM receipts WHERE scope=? AND receipt=?",
                              (self.scope, receipt)).fetchone()
        return row is not None and row[0] == 'acked'

    def reserve(self, receipt: str) -> bool:
        """Insert *receipt* as ``pending`` if absent, returning True if newly reserved."""
        with self.db:
            result = self.db.execute("INSERT OR IGNORE INTO receipts VALUES (?, ?, 'pending', 0)",
                                     (self.scope, receipt))
        return result.rowcount == 1

    def acknowledge(self, receipt: str) -> bool:
        """Record a native ACK, returning whether this identity is newly acknowledged."""
        with self.db:
            result = self.db.execute("INSERT INTO receipts VALUES (?, ?, 'acked', 0) "
                                     "ON CONFLICT(scope, receipt) DO UPDATE SET state='acked' "
                                     "WHERE receipts.state != 'acked'", (self.scope, receipt))
        return result.rowcount == 1

    def claim_notice(self, receipt: str) -> bool:
        """Atomically claim notification display for an acknowledged receipt."""
        with self.db:
            result = self.db.execute("UPDATE receipts SET notified=1 "
                                     "WHERE scope=? AND receipt=? AND state='acked' AND notified=0",
                                     (self.scope, receipt))
        return result.rowcount == 1

    def acknowledge_silent_batch(self, receipts: Sequence[str]) -> None:
        """Record verified non-transient receipts as acknowledged and notified in one commit."""
        if not receipts:
            return
        with self.db:
            self.db.executemany(
                "INSERT INTO receipts VALUES (?, ?, 'acked', 1) "
                "ON CONFLICT(scope, receipt) DO UPDATE SET state='acked', notified=1 "
                "WHERE receipts.state != 'pending' AND (receipts.state != 'acked' OR receipts.notified = 0)",
                [(self.scope, receipt) for receipt in receipts],
            )

    def resolve(self, receipt: str, decision: str) -> None:
        """Resolve an ambiguous pending receipt as ``'received'`` (acked) or ``'retry'`` (deleted)."""
        with self.db:
            if decision == 'received':
                self.db.execute("UPDATE receipts SET state='acked', notified=1 "
                                "WHERE scope=? AND receipt=? AND state='pending'", (self.scope, receipt))
            elif decision == 'retry':
                self.db.execute("DELETE FROM receipts WHERE scope=? AND receipt=? AND state='pending'",
                                (self.scope, receipt))
            else:
                raise ValueError('Unknown receipt resolution')
