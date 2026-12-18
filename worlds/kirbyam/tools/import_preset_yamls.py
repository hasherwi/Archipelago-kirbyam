#!/usr/bin/env python3
"""Convert player YAML files into canonical KirbyAM preset entries and validate them.

Supports both ``python worlds/kirbyam/tools/import_preset_yamls.py ...`` and
``python -m worlds.kirbyam.tools.import_preset_yamls ...``.
"""

from __future__ import annotations

import argparse
import json
import pprint
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from BaseClasses import PlandoOptions  # noqa: E402
from Options import (  # noqa: E402
    Choice,
    ItemLinks,
    NamedRange,
    NumericOption,
    Option,
    OptionCounter,
    OptionList,
    OptionSet,
    PerGameCommonOptions,
    Range,
    Toggle,
    Visibility,
)
from Utils import get_file_safe_name, parse_yaml  # noqa: E402
from worlds.kirbyam import KirbyAmWorld  # noqa: E402
from worlds.kirbyam.health import HealthRange  # noqa: E402
from worlds.kirbyam.options import (  # noqa: E402
    KirbyAmOptions,
    MaximumHealth,
    MinimumHealth,
    validate_generation_options,
)

GAME_NAME = "Kirby & The Amazing Mirror"
DEFAULT_PRESETS_PATH = Path(__file__).resolve().parents[1] / "presets.py"
SUPPORTED_PRESET_OPTION_TYPES: tuple[type[Option[Any]], ...] = (
    NumericOption,
    OptionSet,
    OptionList,
    OptionCounter,
)

_PRESET_VISIBLE = Visibility.simple_ui | Visibility.complex_ui
_COMMON_ITEM_LOCATION_OPTION_KEYS = frozenset(PerGameCommonOptions.type_hints) - {
    "progression_balancing",
    "accessibility",
}
_PRESET_HEADER_DOC = '''"""Option preset definitions for Kirby & The Amazing Mirror.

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
'''


def derive_preset_name(path: Path) -> str:
    """Derive a human-readable preset name from a YAML filename stem."""
    stem = path.stem.strip()
    prefixes = (
        f"{GAME_NAME} - ",
        f"{get_file_safe_name(GAME_NAME)} - ",
    )
    lowered = stem.lower()
    for prefix in prefixes:
        if lowered.startswith(prefix.lower()):
            stem = stem[len(prefix):].strip()
            break
    if not stem:
        raise ValueError(f"Could not derive a non-empty preset name from {str(path)!r}")
    return stem


def parse_preset_spec(spec: str) -> tuple[str | None, Path]:
    """Parse ``[Preset Name=]<path>`` into ``(name_or_none, Path)``."""
    if "=" in spec and not Path(spec).expanduser().is_file():
        name_part, _, path_part = spec.partition("=")
        name = name_part.strip()
        path_text = path_part.strip()
        if not name or not path_text:
            raise ValueError(f"Invalid preset spec {spec!r}; expected 'Preset Name=path.yaml'.")
        return name, Path(path_text)
    return None, Path(spec)


def _unwrap_weighted_mapping(option_name: str, option_cls: type[Option[Any]], raw_mapping: Mapping[Any, Any]) -> Any:
    if issubclass(option_cls, (OptionSet, OptionList)):
        raise ValueError(
            f"Option {option_name!r} ({option_cls.__name__}) does not support weighted mappings in presets."
        )
    positive_keys: list[Any] = []
    for key, weight in raw_mapping.items():
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError(
                f"Option {option_name!r} weight for {key!r} must be a non-negative number, got {weight!r}."
            )
        if weight < 0:
            raise ValueError(f"Option {option_name!r} weight for {key!r} cannot be negative ({weight!r}).")
        if weight > 0:
            positive_keys.append(key)
    if len(positive_keys) != 1:
        raise ValueError(
            f"Option {option_name!r} must have exactly one positive-weight value for a preset, "
            f"found {len(positive_keys)} ({positive_keys!r})."
        )
    return positive_keys[0]


def _canonicalize_scalar_or_container(option_cls: type[Option[Any]], value: Any) -> Any:
    option: Option[Any]
    if issubclass(option_cls, OptionCounter):
        if not isinstance(value, Mapping):
            raise ValueError(f"{option_cls.__name__} expects a mapping, got {type(value).__name__}.")
        option = option_cls.from_any(dict(value))
    else:
        option = option_cls.from_any(value)

    option.verify(KirbyAmWorld, "Preset Validation", PlandoOptions(sum(PlandoOptions)))

    if issubclass(option_cls, Toggle):
        return bool(option.value)
    if issubclass(option_cls, NamedRange):
        if isinstance(value, str) and value.lower() in option_cls.special_range_names:
            return value.lower()
        return int(cast(int, option.value))
    if issubclass(option_cls, Range):
        return int(cast(int, option.value))
    if issubclass(option_cls, Choice):
        return option.current_key
    if issubclass(option_cls, OptionSet):
        return sorted(str(item) for item in option.value)
    if issubclass(option_cls, OptionList):
        return list(option.value)
    if issubclass(option_cls, OptionCounter):
        return {str(key): int(count) for key, count in sorted(option.value.items())}
    raise ValueError(f"Unsupported option class {option_cls.__name__} for presets.")


def extract_option_value(option_name: str, option_cls: type[Option[Any]], raw_value: Any) -> Any:
    """Convert a scalar or single-choice weighted YAML value into its canonical preset value."""
    value = raw_value
    if isinstance(raw_value, Mapping) and not issubclass(option_cls, OptionCounter):
        value = _unwrap_weighted_mapping(option_name, option_cls, raw_value)

    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered.startswith("random-"):
            raise ValueError(
                f"Option {option_name!r} uses {value!r}; special 'random-*' values are not supported in presets."
            )
        if lowered == "random":
            option = option_cls.from_any("random")
            option.verify(KirbyAmWorld, "Preset Validation", PlandoOptions(sum(PlandoOptions)))
            return "random"
        value = value.strip()

    try:
        return _canonicalize_scalar_or_container(option_cls, value)
    except Exception as exc:
        raise ValueError(f"Invalid value {raw_value!r} for option {option_name!r}: {exc}") from exc


def _is_empty_or_default(option_cls: type[Option[Any]], value: Any) -> bool:
    if value is None or value == [] or value == {}:
        return True
    if isinstance(value, Mapping) and isinstance(option_cls.default, str):
        positive = [
            key for key, weight in value.items()
            if isinstance(weight, (int, float)) and not isinstance(weight, bool) and weight > 0
        ]
        if positive and all(isinstance(key, str) and key == option_cls.default for key in positive):
            return True
    if issubclass(option_cls, OptionSet):
        return set(value) == set(option_cls.default)
    if issubclass(option_cls, OptionList):
        return list(value) == list(option_cls.default)
    if issubclass(option_cls, OptionCounter):
        return dict(value) == dict(option_cls.default)
    return bool(value == option_cls.default)


def _is_preset_default(option_cls: type[Option[Any]], canonical_value: Any) -> bool:
    if canonical_value == "random":
        return False
    if issubclass(option_cls, Toggle):
        return int(bool(canonical_value)) == int(option_cls.default)
    if issubclass(option_cls, (Range, Choice)):
        return bool(option_cls.from_any(canonical_value).value == option_cls.default)
    return _is_empty_or_default(option_cls, canonical_value)


def _validate_game_field(yaml_data: Mapping[str, Any]) -> None:
    if "game" not in yaml_data:
        return
    raw_game = yaml_data["game"]
    if isinstance(raw_game, Mapping):
        positive = [name for name, weight in raw_game.items() if isinstance(weight, (int, float)) and weight > 0]
        if len(positive) != 1 or positive[0] != GAME_NAME:
            raise ValueError(f"Expected game {GAME_NAME!r}, found {raw_game!r}.")
        return
    if raw_game != GAME_NAME:
        raise ValueError(f"Expected game {GAME_NAME!r}, found {raw_game!r}.")


def _is_supported_preset_option(option_cls: type[Option[Any]]) -> bool:
    return (
        issubclass(option_cls, SUPPORTED_PRESET_OPTION_TYPES)
        and not issubclass(option_cls, ItemLinks)
        and bool(option_cls.visibility & _PRESET_VISIBLE)
    )


def convert_yaml_to_preset(yaml_data: Mapping[str, Any], *, include_defaults: bool = False) -> dict[str, Any]:
    """Convert a parsed Archipelago player YAML mapping into a canonical preset dictionary."""
    if not isinstance(yaml_data, Mapping):
        raise ValueError("Parsed YAML root must be a mapping.")
    _validate_game_field(yaml_data)

    raw_section = yaml_data.get(GAME_NAME)
    if not isinstance(raw_section, Mapping):
        raise ValueError(f"YAML does not contain a mapping under {GAME_NAME!r}.")

    type_hints = KirbyAmOptions.type_hints
    unknown_keys = sorted(str(key) for key in raw_section if key not in type_hints)
    if unknown_keys:
        raise ValueError(f"Unknown KirbyAM option(s) in YAML: {', '.join(unknown_keys)}")

    preset: dict[str, Any] = {}
    for option_name, option_cls in type_hints.items():
        if option_name not in raw_section:
            continue
        raw_value = raw_section[option_name]
        if not _is_supported_preset_option(option_cls):
            if _is_empty_or_default(option_cls, raw_value):
                continue
            raise ValueError(
                f"Option {option_name!r} ({option_cls.__name__}) cannot have a non-empty value in presets."
            )

        canonical = extract_option_value(option_name, option_cls, raw_value)
        is_default = _is_preset_default(option_cls, canonical)
        if not include_defaults and is_default:
            continue
        if include_defaults and option_name in _COMMON_ITEM_LOCATION_OPTION_KEYS and is_default:
            continue
        preset[option_name] = canonical

    return preset


def _validate_single_option(
    preset_name: str,
    option_name: str,
    option_value: Any,
    type_hints: Mapping[str, type[Option[Any]]],
) -> str | None:
    if option_name not in type_hints:
        return f"Preset {preset_name!r}: unknown option {option_name!r}."

    option_cls = type_hints[option_name]
    if isinstance(option_value, (set, frozenset)):
        return (
            f"Preset {preset_name!r}, option {option_name!r}: use a sorted list rather than a set "
            "for deterministic YAML generation."
        )
    if str(option_value).startswith("random-"):
        return (
            f"Preset {preset_name!r}, option {option_name!r}: special random value {option_value!r} "
            "is not supported for WebHost presets."
        )
    if not (option_cls.visibility & _PRESET_VISIBLE):
        return f"Preset {preset_name!r}, option {option_name!r}: option is not visible in any supported UI."
    if not issubclass(option_cls, SUPPORTED_PRESET_OPTION_TYPES) or issubclass(option_cls, ItemLinks):
        return f"Preset {preset_name!r}, option {option_name!r}: {option_cls.__name__} is unsupported for presets."

    try:
        option = option_cls.from_any(option_value)
        option.verify(KirbyAmWorld, "Test Player", PlandoOptions(sum(PlandoOptions)))
    except Exception as exc:
        return f"Preset {preset_name!r}, option {option_name!r}={option_value!r} failed validation: {exc}"

    if option_value != "random" and isinstance(option_value, str):
        if isinstance(option, NamedRange):
            if option_value not in option.special_range_names:
                return (
                    f"Preset {preset_name!r}, option {option_name!r}: invalid NamedRange value {option_value!r}; "
                    f"expected {sorted(option.special_range_names)} or {option.range_start}-{option.range_end}."
                )
        elif option.name_lookup.get(option.value) != option_value:
            return (
                f"Preset {preset_name!r}, option {option_name!r}={option_value!r} must use canonical key "
                f"{option.name_lookup.get(option.value)!r} rather than an alias."
            )

    return None


def _validate_cross_option_rules(preset_name: str, preset_options: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    type_hints = KirbyAmOptions.type_hints

    min_hp_val = preset_options.get("minimum_health", MinimumHealth.default)
    max_hp_val = preset_options.get("maximum_health", MaximumHealth.default)
    if min_hp_val != "random" and max_hp_val != "random":
        try:
            min_hp = int(MinimumHealth.from_any(min_hp_val).value)
            max_hp = int(MaximumHealth.from_any(max_hp_val).value)
            HealthRange(min_hp, max_hp)
        except Exception as exc:
            errors.append(f"Preset {preset_name!r}: invalid health bounds ({exc}).")

    goal_val = preset_options.get("goal", type_hints["goal"].default)
    mode_val = preset_options.get("ability_randomization_mode", type_hints["ability_randomization_mode"].default)
    weight_val = preset_options.get(
        "ability_randomization_no_ability_weight",
        type_hints["ability_randomization_no_ability_weight"].default,
    )
    if "random" not in (goal_val, mode_val, weight_val):
        try:
            built_fields: dict[str, Any] = {}
            for key, opt_cls in type_hints.items():
                raw = preset_options.get(key, opt_cls.default)
                built_fields[key] = opt_cls.from_any(opt_cls.default if raw == "random" else raw)
            validate_generation_options(KirbyAmOptions(**built_fields), preset_name)
        except Exception as exc:
            errors.append(f"Preset {preset_name!r}: {exc}")

    return errors


def validate_preset(preset_name: str, preset_options: Mapping[str, Any]) -> list[str]:
    """Validate one KirbyAM preset dictionary against Archipelago and KirbyAM rules."""
    errors: list[str] = []
    if not isinstance(preset_name, str) or not preset_name.strip() or preset_name != preset_name.strip():
        errors.append(f"Preset name {preset_name!r} must be a non-empty string with no outer whitespace.")
        return errors

    if not isinstance(preset_options, Mapping):
        errors.append(f"Preset {preset_name!r} must map option names to values.")
        return errors

    type_hints = KirbyAmOptions.type_hints
    for option_name, option_value in preset_options.items():
        if not isinstance(option_name, str):
            errors.append(f"Preset {preset_name!r}: option key {option_name!r} must be a string.")
            continue
        error = _validate_single_option(preset_name, option_name, option_value, type_hints)
        if error is not None:
            errors.append(error)

    if not errors:
        errors.extend(_validate_cross_option_rules(preset_name, preset_options))
    return errors


def validate_presets(presets: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Validate an entire ``OPTIONS_PRESETS`` mapping, including filename collisions."""
    errors: list[str] = []
    seen_filenames: dict[str, str] = {}
    for preset_name, preset_options in presets.items():
        errors.extend(validate_preset(preset_name, preset_options))
        if isinstance(preset_name, str) and preset_name.strip():
            safe_key = get_file_safe_name(f"{GAME_NAME} - {preset_name}").lower()
            if safe_key in seen_filenames:
                errors.append(
                    f"Preset {preset_name!r} collides case-insensitively on template filename with "
                    f"{seen_filenames[safe_key]!r}."
                )
            else:
                seen_filenames[safe_key] = preset_name
    return errors


def load_preset_from_yaml_file(
    path: Path,
    *,
    preset_name: str | None = None,
    include_defaults: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Read a YAML file (including UTF-8 BOM) and convert it into ``(name, preset_dict)``."""
    resolved_name = preset_name.strip() if preset_name is not None else derive_preset_name(path)
    if not resolved_name:
        raise ValueError(f"Preset name cannot be empty for {str(path)!r}.")
    content = path.read_text(encoding="utf-8-sig")
    parsed = parse_yaml(content)
    if not isinstance(parsed, Mapping):
        raise ValueError(f"Expected a YAML mapping at top level of {str(path)!r}.")
    return resolved_name, convert_yaml_to_preset(parsed, include_defaults=include_defaults)


def _format_literal(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return repr(value)
    if isinstance(value, list):
        formatted = "[" + ", ".join(_format_literal(item) for item in value) + "]"
        if len(formatted) <= 80:
            return formatted
        lines = ["["]
        lines.extend(f"            {_format_literal(item)}," for item in value)
        lines.append("        ]")
        return "\n".join(lines)
    if isinstance(value, dict):
        if not value:
            return "{}"
        formatted = "{" + ", ".join(f"{json.dumps(k)}: {_format_literal(v)}" for k, v in value.items()) + "}"
        if len(formatted) <= 80:
            return formatted
        lines = ["{"]
        lines.extend(f"            {json.dumps(k)}: {_format_literal(v)}," for k, v in value.items())
        lines.append("        }")
        return "\n".join(lines)
    return pprint.pformat(value)


def render_presets_module(presets: Mapping[str, Mapping[str, Any]]) -> str:
    """Validate presets and render formatted source code for ``worlds/kirbyam/presets.py``."""
    errors = validate_presets(presets)
    if errors:
        raise ValueError("Cannot render presets module:\n- " + "\n- ".join(errors))

    lines: list[str] = [_PRESET_HEADER_DOC.rstrip(), ""]
    if not presets:
        lines.append("OPTIONS_PRESETS: dict[str, dict[str, Any]] = {}")
        return "\n".join(lines) + "\n"

    lines.append("OPTIONS_PRESETS: dict[str, dict[str, Any]] = {")
    for preset_name, preset_options in presets.items():
        if not preset_options:
            lines.append(f"    {json.dumps(preset_name)}: {{}},")
            continue
        lines.append(f"    {json.dumps(preset_name)}: {{")
        for option_name, option_value in preset_options.items():
            lines.append(f"        {json.dumps(option_name)}: {_format_literal(option_value)},")
        lines.append("    },")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _collect_yaml_specs(yaml_args: Sequence[str], directory: str | None) -> list[tuple[str | None, Path]]:
    specs: list[tuple[str | None, Path]] = [parse_preset_spec(item) for item in yaml_args]
    if directory is not None:
        dir_path = Path(directory)
        if not dir_path.is_dir():
            raise ValueError(f"Preset YAML directory does not exist: {str(dir_path)!r}")
        specs.extend((None, p) for p in sorted(dir_path.glob("*.yaml")) if p.is_file())
    return specs


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "yamls",
        nargs="*",
        help="Input preset YAML path or 'Preset Name=path/to/preset.yaml'.",
    )
    parser.add_argument(
        "--dir",
        dest="directory",
        default=None,
        help="Directory containing preset *.yaml files (sorted by filename).",
    )
    parser.add_argument(
        "--include-defaults",
        action="store_true",
        help="Emit KirbyAM options even when they equal their default values.",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write the generated Python module instead of printing to stdout.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_PRESETS_PATH,
        help=f"Target Python file for --write (default: {DEFAULT_PRESETS_PATH}).",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate worlds.kirbyam.presets.OPTIONS_PRESETS and exit without writing.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for validating or importing KirbyAM option presets."""
    parser = _build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.validate_only:
        from worlds.kirbyam.presets import OPTIONS_PRESETS

        errors = validate_presets(OPTIONS_PRESETS)
        if errors:
            for error in errors:
                sys.stderr.write(f"{error}\n")
            return 1
        sys.stdout.write(f"Validated {len(OPTIONS_PRESETS)} KirbyAM preset(s).\n")
        return 0

    try:
        specs = _collect_yaml_specs(args.yamls, args.directory)
        if not specs:
            parser.error("Provide at least one YAML path, --dir, or --validate-only.")

        presets: dict[str, dict[str, Any]] = {}
        for explicit_name, yaml_path in specs:
            name, converted = load_preset_from_yaml_file(
                yaml_path,
                preset_name=explicit_name,
                include_defaults=args.include_defaults,
            )
            if name in presets:
                raise ValueError(f"Duplicate preset name {name!r}.")
            presets[name] = converted

        rendered = render_presets_module(presets)
    except Exception as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    if args.write:
        cast(Path, args.output).write_text(rendered, encoding="utf-8")
        sys.stdout.write(f"Wrote {len(presets)} preset(s) to {args.output}.\n")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
