"""Option preset definitions for Kirby & The Amazing Mirror.

Archipelago's ``Options.generate_yaml_templates()`` reads
``KirbyAmWebWorld.options_presets`` and emits preset template YAMLs under
``Presets/Kirby & The Amazing Mirror - <Preset Name>.yaml``. WebHost uses the
same dictionary on the player options page.

Supported canonical preset value types (per ``docs/world api.md`` and
``test/webhost/test_option_presets.py``):
- ``Choice``: canonical ``option_<name>`` key string (no aliases) or ``"random"``.
- ``Toggle`` / ``DefaultOnToggle``: ``bool`` (``True`` / ``False``) or ``"random"``.
- ``Range``: ``int`` within ``[range_start, range_end]`` or ``"random"``.
- ``NamedRange``: ``int``, a ``special_range_names`` key string, or ``"random"``.
- ``OptionSet``: sorted ``list[str]`` of valid keys (use ``list``, not ``set``,
  for deterministic YAML output across ``PYTHONHASHSEED``).
- ``OptionCounter``: ``dict[str, int]``.

Disallowed by Archipelago presets/WebHost:
- ``"random-*"`` variants (``random-low``, ``random-high``, ``random-range-...``)
- Choice aliases, ``item_links``, ``plando_items``, and hidden options.

KirbyAM-specific constraints:
- ``minimum_health <= maximum_health`` (within ``1..10``).
- Avoid combinations rejected by ``validate_generation_options`` (for example,
  ``goal: "full_completion"`` with ``ability_randomization_mode:
  "completely_random"`` and ``ability_randomization_no_ability_weight: 100``).

To populate this module from supplied preset YAML files, run:
    python worlds/kirbyam/tools/import_preset_yamls.py <preset.yaml ...> --write
"""

from __future__ import annotations

from typing import Any

OPTIONS_PRESETS: dict[str, dict[str, Any]] = {
    "Beginner": {
        "start_with_all_maps": True,
        "retain_ability_on_hit": True,
        "random_starting_abilities": 5,
    },
    "Standard": {
        "ability_randomization_mode": "shuffled",
        "ability_randomization_statues": True,
        "room_sanity": True,
    },
    "Challenge": {
        "advanced_logic": True,
        "enable_traps": True,
        "enemy_health_multiplier": 200,
        "minimum_health": 3,
        "ability_randomization_mode": "shuffled",
        "ability_randomization_statues": True,
        "room_sanity": True,
    },
}
