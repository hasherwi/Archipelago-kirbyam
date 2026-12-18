"""Historical hashes remain exact after the separately reviewed Phone delta."""
from pathlib import Path

import pytest

from .support.phone_activation_history import items_before_phone

ROOT = Path(__file__).parents[1]


def test_items_projection_accepts_lf_and_crlf_only():
    raw = (ROOT / 'data/items.json').read_bytes().replace(b'\r\n', b'\n')
    assert items_before_phone(raw) == items_before_phone(raw.replace(b'\n', b'\r\n'))
    for bad in (raw.replace(b'3860502', b'3860501'),
                raw.replace(b'3860502', b'3860503'),
                raw.replace(b'3860301', b'3860304'),
                raw.replace(b'3860302', b'3860304'),
                raw.replace(b'3860303', b'3860304'),
                raw.replace(b'3860126', b'3860127'),
                raw.replace(b'3860416', b'3860417'),
                raw.replace(b'3860056', b'3860057'),
                raw.replace(b'3860111', b'3860112'),
                raw.replace(b'PROGRESSION', b'USEFUL', 1), raw + b'\n',
                raw.replace(b'"Phone", "Battery"', b'"Battery", "Phone"')):
        with pytest.raises(AssertionError):
            items_before_phone(bad)
