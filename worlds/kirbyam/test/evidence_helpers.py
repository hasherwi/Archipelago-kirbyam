"""Portable integrity checks for tracked text evidence inputs."""

from pathlib import Path
from typing import Any


def canonical_text_bytes(path: Path) -> bytes:
    """Undo Git checkout CRLF conversion, preserving all other source bytes."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def current_expected_source_policy(recorded_policy: dict[str, Any]) -> dict[str, Any]:
    """Project historical evidence onto the current generator's policy fields."""
    expected = recorded_policy.copy()
    if "ability_randomization_minny" in expected and expected.pop("ability_randomization_minny") is not False:
        raise AssertionError("Only the historical false Minny option can be projected out")
    return expected
