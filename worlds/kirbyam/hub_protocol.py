"""Fail closed for incompatible Hub item IDs, transport and saved checks."""
from typing import Any

from .rom_profile import DEFAULT_ROM_PROFILE

HUB_PROTOCOL_VERSION = 2
HUB_MARKER_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("hub_info")
HUB_MARKER = b"APHUB02\0"


def hub_slot_version(slot: dict[str, Any]) -> int:
    """Validate and return the Hub connection protocol version from *slot*."""
    version = slot.get("hub_connection_protocol_version")
    if type(version) is not int or version != HUB_PROTOCOL_VERSION:
        raise ValueError("unsupported Hub connection protocol; regenerate seed and patch")
    return version
