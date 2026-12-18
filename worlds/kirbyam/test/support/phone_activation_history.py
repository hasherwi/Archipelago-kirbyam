"""Exact test-only reversal of Phone activation, not refreshed native evidence."""
import hashlib
import re
from typing import Any

PHONE_ITEM_SUFFIX = b'''  },
  "PHONE_A_FRIEND": {
    "label": "Phone a Friend",
    "classification": "PROGRESSION",
    "item_id": 3860501,
    "tags": ["Phone", "Unique"]
  }
}
'''

TRAP_CATALOG_INSERTION = b'''  "TRAP_NARCOLEPSY": {
    "label": "Narcolepsy",
    "classification": "TRAP",
    "item_id": 3860301,
    "tags": ["Trap"]
  },
  "TRAP_RANDOM_TELEPORT": {
    "label": "Random Teleport Trap",
    "classification": "TRAP",
    "item_id": 3860302,
    "tags": ["Trap"]
  },
'''


STARTING_MIRROR_CATALOG_INSERTION = b'''  "HUB_CONNECTION_STARTING_MIRROR": {
    "label": "Room 1-01 Mirror - Hub Connection",
    "classification": "PROGRESSION",
    "item_id": 3860416,
    "tags": [
      "HubConnections",
      "Progression",
      "Unique"
    ]
  },
'''

RAINBOW_AREA_KEY_CATALOG_INSERTION = b'''  "AREA_KEY_1": {
    "label": "Rainbow Route - Area Key",
    "classification": "PROGRESSION",
    "item_id": 3860056,
    "tags": ["AreaKeys", "Unique"]
  },
'''

_ITEM_LABEL_RENAMES_1150 = (
    (b'"label": "1-Up"', b'"label": "1 Up"'),
    (b'"label": "Narcolepsy Trap"', b'"label": "Narcolepsy"'),
    (b'"label": "Vitality Counter #1"', b'"label": "Carrot Castle - Vitality Counter"'),
    (b'"label": "Vitality Counter #2"', b'"label": "Olive Ocean - Vitality Counter"'),
    (b'"label": "Vitality Counter #3"', b'"label": "Radish Ruins - Vitality Counter"'),
    (b'"label": "Vitality Counter #4"', b'"label": "Candy Constellation - Vitality Counter"'),
    (b'"label": "Moonlight Mansion Room 11 - Lever Wall"', b'"label": "Moonlight Mansion 2-11 - Lever Wall"'),
    (b'"label": "Olive Ocean Room 13 - Lever Wall"', b'"label": "Olive Ocean 6-13 - Lever Wall"'),
    (b'"label": "Carrot Castle Room 05 - Lever Wall"', b'"label": "Carrot Castle 5-05 - Lever Wall"'),
    (b'"label": "Radish Ruins Room 12 - Lever Wall"', b'"label": "Radish Ruins 8-12 - Lever Wall"'),
    (b'"label": "Spray Paint: Pink"', b'"label": "Spray Paint #1"'),
    (b'"label": "Spray Paint: Yellow"', b'"label": "Spray Paint #2"'),
    (b'"label": "Spray Paint: Red"', b'"label": "Spray Paint #3"'),
    (b'"label": "Spray Paint: Green"', b'"label": "Spray Paint #4"'),
    (b'"label": "Spray Paint: Snow"', b'"label": "Spray Paint #5"'),
    (b'"label": "Spray Paint: Carbon"', b'"label": "Spray Paint #6"'),
    (b'"label": "Spray Paint: Ocean"', b'"label": "Spray Paint #7"'),
    (b'"label": "Spray Paint: Sapphire"', b'"label": "Spray Paint #8"'),
    (b'"label": "Spray Paint: Grape"', b'"label": "Spray Paint #9"'),
    (b'"label": "Spray Paint: Emerald"', b'"label": "Spray Paint #10"'),
    (b'"label": "Spray Paint: Orange"', b'"label": "Spray Paint #11"'),
    (b'"label": "Spray Paint: Chocolate"', b'"label": "Spray Paint #12"'),
    (b'"label": "Spray Paint: Cherry"', b'"label": "Spray Paint #13"'),
    (b'"label": "Spray Paint: Chalk"', b'"label": "Spray Paint #14"'),
    (b'"label": "Rainbow Route Room 01 - Hub Connection"', b'"label": "Room 1-01 Mirror - Hub Connection"'),
    (b'"label": "Copy Ability Room"', b'"label": "Copy Ability Room Access"'),
)

PROGRESSIVE_CELL_BATTERY_CATALOG_SUFFIX = b'''  },
  "PROGRESSIVE_CELL_BATTERY": {
    "label": "Progressive Cell Battery",
    "classification": "PROGRESSION",
    "item_id": 3860502,
    "tags": ["Phone", "Battery"],
    "reward_art": "PHONE"
  }
}
'''


AMNESIA_TRAP_CATALOG_INSERTION = b'''  "TRAP_AMNESIA": {
    "label": "Amnesia Trap",
    "_comment": "Strips Kirby's current Copy Ability (without spawning a re-inhalable star) and temporarily prevents learning or transforming into copy abilities.",
    "classification": "TRAP",
    "item_id": 3860303,
    "tags": ["Trap"],
    "transient_receipt": true
  },
'''

MASTER_ABILITY_CATALOG_INSERTION = b'''  "ABILITY_UNLOCK_MASTER": {
    "label": "Master Ability",
    "classification": "PROGRESSION",
    "item_id": 3860126,
    "tags": ["Abilities", "Unique"]
  },
'''


def items_before_phone(raw: bytes) -> bytes:
    """Reverse Issue #1162, Issue #1209, Issue #1147, Issue #1227, Issue #1150 label renames, battery classification, and prior catalog additions."""
    raw = raw.replace(b'\r\n', b'\n')
    assert raw.endswith(PROGRESSIVE_CELL_BATTERY_CATALOG_SUFFIX)
    raw = raw[:-len(PROGRESSIVE_CELL_BATTERY_CATALOG_SUFFIX)] + b'''  },
  "PHONE_A_FRIEND": {
    "label": "Phone a Friend",
    "classification": "PROGRESSION",
    "item_id": 3860501,
    "tags": ["Phone", "Unique"],
    "reward_art": "PHONE"
  }
}
'''
    assert raw.count(AMNESIA_TRAP_CATALOG_INSERTION) == 1
    raw = raw.replace(AMNESIA_TRAP_CATALOG_INSERTION, b'', 1)
    assert raw.count(MASTER_ABILITY_CATALOG_INSERTION) == 1
    raw = raw.replace(MASTER_ABILITY_CATALOG_INSERTION, b'', 1)
    for current_token, historical_token in (
        (b'"TRAP_SLEEP":', b'"TRAP_NARCOLEPSY":'),
        (b'"label": "Sleep Trap"', b'"label": "Narcolepsy Trap"'),
    ):
        assert raw.count(current_token) == 1
        raw = raw.replace(current_token, historical_token, 1)
    for current_label, historical_label in _ITEM_LABEL_RENAMES_1150:
        assert raw.count(current_label) == 1
        raw = raw.replace(current_label, historical_label, 1)
    # Remove only the later item metadata and verify the immediate historical input.
    raw, receipts = re.subn(rb',\n    "transient_receipt": true(?=[,\n])', b'', raw)
    raw, art = re.subn(rb',\n    "reward_art": "[A-Z0-9_]+"(?=\n)', b'', raw)
    assert (receipts, art) == (15, 114)
    assert hashlib.sha256(raw).hexdigest() == (
        '416992d495b140c8d34e28462ba11098903655253d8bb0447f41e14be6d95a0d')
    # Sleep remains a unique gated unlock, but its AP classification changed.
    sleep = b'"label": "Sleep Ability",\n    "classification": "FILLER",\n    "item_id": 3860111,'
    assert raw.count(sleep) == 1
    raw = raw.replace(sleep, sleep.replace(b'FILLER', b'USEFUL'), 1)
    # 36d9ebcd made the existing Beam item progression when ability gating is active.
    beam = b'"label": "Beam Ability",\n    "classification": "PROGRESSION",\n    "item_id": 3860107,'
    assert raw.count(beam) == 1
    raw = raw.replace(beam, beam.replace(b'PROGRESSION', b'USEFUL'), 1)
    assert hashlib.sha256(raw).hexdigest() == 'ec3fdad4a43eb9ef0a3bf0c5f2ab73d17ca0682287e392f5d9d73a37965a23c1'
    for item_id in range(3860002, 3860010):
        explicit_id = f'    "item_id": {item_id},\n'.encode()
        assert raw.count(explicit_id) == 1
        raw = raw.replace(explicit_id, b'', 1)
    assert hashlib.sha256(raw).hexdigest() == 'a780255a758f82dc1f158343b339203b3f1cc35aa823ba63c001fc7278c17738'
    battery = b'"classification": "USEFUL",\n    "item_id": 3860027'
    assert raw.count(battery) == 1
    raw = raw.replace(battery, battery.replace(b'USEFUL', b'FILLER'), 1)
    assert hashlib.sha256(raw).hexdigest() == (
        'c3dc98375cdefea7e60378a9837d90c179007cb37901650dcddd1ac00292b806')
    assert raw.count(RAINBOW_AREA_KEY_CATALOG_INSERTION) == 1
    raw = raw.replace(RAINBOW_AREA_KEY_CATALOG_INSERTION, b'', 1)
    assert hashlib.sha256(raw).hexdigest() == (
        'd212a0b44e9ea3db96427a916ce2bb1c5112c0fb861526058ec979abe181d507')
    assert raw.count(STARTING_MIRROR_CATALOG_INSERTION) == 1
    raw = raw.replace(STARTING_MIRROR_CATALOG_INSERTION, b'', 1)
    assert hashlib.sha256(raw).hexdigest() == (
        '74fa44a5e18e22bf3ac529008854d852d1538b69393f577e2b44bbdc3ff2e60c')
    assert raw.count(TRAP_CATALOG_INSERTION) == 1
    raw = raw.replace(TRAP_CATALOG_INSERTION, b'', 1)
    assert hashlib.sha256(raw).hexdigest() == (
        'de4ecaaa79208b78f9054aa364caba91a0d10e211d2e68ab55c2a23881825d8d')
    assert raw.endswith(PHONE_ITEM_SUFFIX)
    result = raw[:-len(PHONE_ITEM_SUFFIX)] + b'  }\n}\n'
    assert hashlib.sha256(result).hexdigest() == (
        '8c55b3b53f973bee4a6ecd5b8409d6ec4204e60cae13f676077d111d1630ddea')
    return result


def use_legacy_single_phone_pool_count(monkeypatch: Any) -> None:
    """Project Progressive Cell Battery pool multiplicity (3 -> 1) for pre-#1147 RNG replays."""
    import worlds.kirbyam as kirbyam_pkg

    monkeypatch.setattr(kirbyam_pkg, "BATTERY_CAPACITY_ITEM_COUNT", 1)

