"""Random Teleport's delivery identity and versioned receipt lottery word."""

from hashlib import sha256

from .data import data
from .rom_profile import DEFAULT_ROM_PROFILE

RANDOM_TELEPORT_ITEM_ID = data.item_key_to_id["TRAP_RANDOM_TELEPORT"]
RANDOM_TELEPORT_ITEM_NAME = data.items[RANDOM_TELEPORT_ITEM_ID].label
RANDOM_TELEPORT_ROM_MARKER_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("random_teleport_info")
RANDOM_TELEPORT_ROM_MARKER = b"APR2"
RANDOM_TELEPORT_NONCE_ADDR = DEFAULT_ROM_PROFILE.transport_addr("random_teleport_nonce")
RANDOM_TELEPORT_EPOCH_ADDR = DEFAULT_ROM_PROFILE.transport_addr("random_teleport_epoch")


# Priority mirrors are chosen only from items preceding this receipt.
RANDOM_TELEPORT_CONNECTION_BITS = {
    data.item_key_to_id["HUB_CONNECTION_RAINBOW_ROUTE_EAST"]: 29,
    data.item_key_to_id["HUB_CONNECTION_RAINBOW_ROUTE_SOUTH"]: 30,
    data.item_key_to_id["HUB_CONNECTION_RAINBOW_ROUTE_WEST"]: 31,
}


def teleport_nonce(scope: str, key: str) -> int:
    """Independently sample each receipt; retrying its identity keeps this word."""
    identity = f"kirbyam-random-teleport-v1:{scope}:{key}".encode()
    return (int.from_bytes(sha256(identity).digest()[:4], "little") & 0x1FFFFFFF) or 1
