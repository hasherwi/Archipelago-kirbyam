# Static enemy and statue compartment crosswalk

From the repository root, generate the audit without a ROM or emulator:

```sh
python worlds/kirbyam/tools/audit_source_compartments.py --output source-compartments.json
python worlds/kirbyam/tools/audit_source_compartments.py --output remaining-623.json --native-room 623 --unresolved-only
```

Use `counts` and `unresolved_ap_placements_by_native_room` to choose a batch.
`--unresolved-only` filters **AP ownership**, not physical-side status. A
unique AP owner is a topology join only. Multiple aliases remain candidates;
neither an alias name nor nearby coordinates proves the source is on its side
of a wall, gate, or door. Outside-Adventure placements are marked separately.

`reviewed_physical_side` is independent of AP ownership and access: it contains
either the exact placement annotation or an already reviewed room-owned graph
node and its native approach/acquisition evidence. The latter currently adds
the n402 [Waddle Doo lower gallery](candy-room12-beam-witness.md) and n825
[Hot Head lower approach before Frosty](olive-sound-effects-fire.md), by exact
inventory ID. It does not grant a source in logic. To add additional sides,
first pin the exact template to a verified door approach or collision pocket;
an alias join by itself cannot support any more assignments. Keep evidence in
the owning data, not a second inventory or generated report checked into Git.
