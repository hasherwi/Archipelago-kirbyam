"""Kirby AM test base classes and fixtures."""
from contextlib import contextmanager
from unittest.mock import patch

from test.bases import WorldTestBase
from .. import KirbyAmWorld


class KirbyAmTestBase(WorldTestBase):
    """Base class for Kirby AM world tests."""

    game = "Kirby & The Amazing Mirror"
    world: KirbyAmWorld


@contextmanager
def patch_client_loggers():
    """Capture shared player messages and Kirby's file-only messages in one mock."""
    with patch("CommonClient.logger") as logger, patch("worlds.kirbyam.client._DIAGNOSTIC_LOGGER", logger):
        yield logger
