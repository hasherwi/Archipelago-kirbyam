# Custom Player Color Palettes

Create a custom Kirby color in your YAML or WebHost options using just two settings under **Cosmetics**:

1. Set `starting_kirby_color` to `user_provided_custom`.
2. Set `user_provided_color` to 1, 2, or 3 hex colors (`#RRGGBB` or `RRGGBB`).

## Quick Start Examples

**Body + Feet colors (recommended — 2 hex colors):**

```yaml
Kirby & The Amazing Mirror:
  starting_kirby_color: user_provided_custom
  user_provided_color: "#38B6FF, #FF4FA3"
```

> **YAML tip:** Always quote values containing `#` (such as `"#38B6FF, #FF4FA3"`), because an unquoted `#` starts a YAML comment. You may also omit the `#` sign (`38B6FF, FF4FA3`) without quotes.

**Single Main Body color (1 hex color — feet & shading auto-generated):**

```yaml
Kirby & The Amazing Mirror:
  starting_kirby_color: user_provided_custom
  user_provided_color: "#38B6FF"
```

**Body + Feet + Outline colors (3 hex colors):**

```yaml
Kirby & The Amazing Mirror:
  starting_kirby_color: user_provided_custom
  user_provided_color: "#38B6FF, #FF4FA3, #102040"
```

## How Shorthand Color Synthesis Works

| Colors provided | Slots controlled | Automatic synthesis |
| --- | --- | --- |
| **1 color** (`Body`) | Main body color | Synthesizes a 7-shade body ramp (`normal[2..8]`), complementary feet ramp (`normal[9..11]`), `#000000` outline (`normal[1]`), standard neutral/eye-shine accents (`normal[12..15]`), and matching UFO saucer (`ufo`) and HUD (`hud`) palettes. |
| **2 colors** (`Body, Feet`) | Main body + feet | Uses your 1st color for the 7-shade body ramp and your 2nd color for the 3-shade feet ramp, with `#000000` outline and derived UFO/HUD rows. |
| **3 colors** (`Body, Feet, Outline`) | Main body + feet + outline | Uses your 3rd color for Kirby's outline (`normal[1]`). |
| **15 colors** (`c1..c15`) | Full sprite palette (`slots 1..15`) | Maps your 15 hex colors directly to `normal[1..15]` with transparent `slot 0` and derived UFO/HUD rows. |
| **16 colors** (`c0..c15`) | Complete sprite row (`slots 0..15`) | Maps all 16 hex colors directly; `slot 0` must decode to `#000000` (transparent). |

When `starting_kirby_color` is set to anything else (including `pink`, curated colors, `random`, or any dynamic `random_color_per_*` mode), `user_provided_color` is ignored and no custom palette is embedded. Note also that `starting_kirby_color: random` never rolls `user_provided_custom`.

## Advanced Option: Schema v1 JSON

For full control over `ufo` and `hud` rows, custom palette names, or multi-palette dynamic reroll packs (`240..247`), `user_provided_color` also accepts a Schema v1 inline JSON object:

```yaml
Kirby & The Amazing Mirror:
  starting_kirby_color: user_provided_custom
  user_provided_color: '{"schema_version":1,"key":"aqua_star","name":"Aqua Star","palettes":{"normal":["#000000","#000000","#B8F8F8","#68E0F0","#30B8E8","#1088C8","#085898","#003060","#001838","#48D0FF","#1890E0","#085098","#949438","#C8C858","#ECEC78","#FFFFFF"]}}'
```

- `schema_version`: integer `1`.
- `key`: `1..48` lowercase `[a-z_][a-z0-9_]*` identifier (cannot collide with built-in color keys or mode names such as `pink`, `user_provided_custom`, `random`, etc.).
- `name`: `1..48` printable characters.
- `palettes`: requires `"normal"` (16 colors: RGB555 integers `0..32767` or `"#RRGGBB"` hex); optional `"ufo"` and `"hud"` rows are auto-derived if omitted. Slot `0` must decode to `0`.
- Multi-palette pack: pass `"colors": [...]` (1–8 entries) and optional `"selected": "<key>"`.
