# Custom Player Color Palettes

You can supply your own custom Kirby palettes directly via `starting_kirby_color` during seed generation without modifying the APWorld.

## Quick Start

1. **Inline JSON** (works in any YAML, including remote multiworlds):

```yaml
Kirby & The Amazing Mirror:
  starting_kirby_color: '{"schema_version":1,"key":"aqua_star","name":"Aqua Star","palettes":{"normal":["#000000","#000000","#B8F8F8","#68E0F0","#30B8E8","#1088C8","#085898","#003060","#001838","#48D0FF","#1890E0","#085098","#949438","#C8C858","#ECEC78","#FFFFFF"]}}'
```

2. **Palette file in your palettes folder** (convenient for local/self-hosted generation):

Set `kirby_am_settings.custom_palettes_dir` in `host.yaml` (or place files under `<Archipelago user dir>/kirbyam_palettes/`), then reference only the `.json` filename:

```yaml
Kirby & The Amazing Mirror:
  starting_kirby_color: aqua_star.json
```

For security, file references only allow flat `.json` filenames (`[A-Za-z0-9][A-Za-z0-9._-]*\.json`) resolved strictly inside your configured `custom_palettes_dir` (path separators, `..`, symlinks escaping the folder, and files over 16 KiB are rejected).

## JSON Schema (Version 1)

### Single Palette

```json
{
  "schema_version": 1,
  "key": "aqua_star",
  "name": "Aqua Star",
  "palettes": {
    "normal": [0, 0, 31710, 30477, 29414, 25122, 19625, 12486, 7200, 32585, 28739, 19529, 12915, 20215, 27581, 32767],
    "ufo": [...],
    "hud": [...]
  }
}
```

### Multi-Palette Pack (1–8 entries)

You can also bundle 1–8 palettes in a single file with `"colors"` and an optional `"selected"` key:

```json
{
  "schema_version": 1,
  "selected": "aqua_star",
  "colors": [
    {
      "key": "aqua_star",
      "name": "Aqua Star",
      "palettes": { "normal": [0, "#000000", "#B8F8F8", "#68E0F0", "#30B8E8", "#1088C8", "#085898", "#003060", "#001838", "#48D0FF", "#1890E0", "#085098", "#949438", "#C8C858", "#ECEC78", "#FFFFFF"] }
    },
    {
      "key": "violet_star",
      "name": "Violet Star",
      "palettes": { "normal": [0, "#000000", "#F8C8FF", "#D888F0", "#A848D0", "#7820A0", "#481070", "#280848", "#180028", "#E090FF", "#A840D8", "#681898", "#949438", "#C8C858", "#ECEC78", "#FFFFFF"] }
    }
  ]
}
```

`selected` is optional; when omitted, the first entry in `colors` is chosen as your initial color. All entries in the pack (`240..247`) are embedded into the ROM and available to dynamic reroll helpers in the client.

## Field Rules & Validation

- `schema_version`: must equal integer `1`.
- `key`: `1..48` lowercase `[a-z_][a-z0-9_]*` identifier, unique within packs, and cannot collide with built-in palette keys or mode names (`pink`, `shadow`, `random`, `random_color_per_room`, `random_color_per_hit`, `random_color_per_death`, `custom`, `custom_color`, etc.).
- `name`: `1..48` non-control printable characters shown in generation and client logs.
- `palettes`: object requiring `"normal"` (16 colors). `"ufo"` and `"hud"` are optional—when omitted, compatible saucer and HUD rows are automatically derived from `"normal"`.
- **Color values:** Each slot may be an integer GBA RGB555 word (`0..32767` / `0x7FFF`) or a `"#RRGGBB"` hex string (converted cleanly to RGB555). Index `0` in every row **must** decode to `0` (`0` or `"#000000"`, transparent).
- **ROM & Slot Behavior:** Player palettes are embedded directly in the generated ROM (`0x0901F100`, max 8 entries). No palette pixel arrays are ever downloaded or trusted from network packets.
