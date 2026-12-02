"""Fail closed for incompatible Hub item IDs, transport and saved checks."""
HUB_PROTOCOL_VERSION = 2
HUB_MARKER_OFFSET = 0x1000008
HUB_MARKER = b"APHUB02\0"


def hub_slot_version(slot: dict) -> int:
    version = slot.get("hub_connection_protocol_version")
    if type(version) is not int or version != HUB_PROTOCOL_VERSION:
        raise ValueError("unsupported Hub connection protocol; regenerate seed and patch")
    return version
