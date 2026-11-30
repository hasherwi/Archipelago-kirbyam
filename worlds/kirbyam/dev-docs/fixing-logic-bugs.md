# Fix a KirbyAM logic bug after 1.0.0

Use this guide when a player can reach something that logic rejects, or when
generation expects a route the player cannot perform. A logic fix should make
generation and Tracker agree with the game, not make the game match the solver.
Keep original timers and geometry unless you are deliberately changing gameplay.

## 1. Reproduce the exact failure

- Record the APWorld revision, numeric seed from the generation log (not the
  archive name), affected slot, exact location ID or directed entrance, and the
  observed failure. Keep the original player YAMLs and filenames; the generator
  assigns slots in case-insensitive filename order. For a multiworld, keep all
  player YAMLs. Record the relevant host or CLI settings, including plando,
  race mode, player count, and weights or meta YAMLs where used. Do not post
  auth tokens, ROMs, or saves.
- Capture the specific arrival side, starting ability and HP, how the ability
  was acquired, the room transitions, and whether the native check fired. An
  Archipelago acknowledgment is separate. A switch press, room visit, and
  downstream chest are not interchangeable.
- Regenerate with the reported seed and settings in a clean output directory.
  Use the same revision and player YAMLs, not a nearby sample with similar
  settings. If the current client rejects an obsolete slot, reproduce the old
  run at its recorded revision first, then use a new seed to verify the fix.
  Race mode reseeds the weighted option roll, so the same number and YAMLs
  may not reproduce a race. Preserve the rolled options; a fixed-options
  replay is diagnostic unless you confirm the original item placements.

From an Archipelago source checkout:

```sh
python Generate.py --seed 1197 --player_files_path path/to/player-yamls --outputpath path/to/repro-output
```

`1197` is an example, not a default. The
[rollout tests](../test/test_standard_carry_rollout_matrix.py) contain the
options for the recorded Wheel and Warp regressions. Compare generation and
Universal Tracker on the same emitted archive. If generation rejects and emits
no archive, assert the rejection and its cause rather than inventing Tracker
output.

## 2. Find the owner before changing a rule

| Symptom | Start here |
| --- | --- |
| A directed mirror, obstacle, or exact check route is wrong | [rooms.json](../data/regions/rooms.json) and its [schema](../data/regions/rooms_schema.md). Search by the location key or entrance, then the traversal target and witness. |
| The native actor or granted ability is wrong | [ability source inventory](../data/ability_source_inventory.json) for the placement, [enemies.json](../data/enemies.json) for the type, and [abilities.json](../data/abilities.json) for permission facts. Use the actual source key and native room, not the name of a nearby actor. |
| The wrong location or event is reported | [locations.json](../data/locations.json) for check identity; the owning [room](../data/regions/rooms.json) for access; [hub_switch_contract.json](../data/hub_switch_contract.json) for native Big Switch reporting. Edit the owning JSON, not the generated mapping. |
| A goal is completed or reported at the wrong time | [goal_logic.json](../data/goal_logic.json) for the selected goal and its logical prerequisites. Check the native signal and the AP acknowledgment independently; they are not new goal definitions. |
| An ability is only owned, or a consumable is only available later | Check acquisition and any independent access requirements. A permission does not equip Kirby; a battery does not make a refill location reachable. |

Do not add a file per route. Put the facts on the owning record and reuse
graph parts, source sets, and existing capabilities. Python should validate,
compile, and evaluate the data. If a declarative concept is missing, add a
reusable narrowly validated field rather than one special case in each solver.

## 3. Worked examples

### A. A valid route is longer in logic than in the game

The lower Wheel Race chest (**3960567**) had a modeled detour through native room
110. At stock timing, Kirby copied the local Wheelie in room 140, crossed into
room 108 once, and opened the chest without the reset. A shorter evidence-backed
edge was added to the **local Wheelie graph**, not to every graph for the chest.
The old alternative was still valid and did not have to be deleted.

This is the direct edge from the local graph in
[the owning room catalog](../data/regions/rooms.json):

```json
{
  "from": "step1",
  "to": "chest",
  "evidence": "docs/traversal-logic.md#direct-stock-wheelie-route",
  "capability": "wheel_race"
}
```

The source has to grant Wheel and Kirby has to have its permission when gated.
A stock Wheelie run does not prove a randomized statue route. That was a separate
test: the west room 190 statue gave Sword, then Wheel after Kirby discarded and
retouched it, and Kirby carried Wheel across exactly two rooms. Its separate
[reviewed lane](../docs/traversal-logic.md#direct-west-n190-live-statue-route)
does not admit other statue or Shuffle settings. Test the actual grant and unlock,
then remove each in a negative control. An earlier timing input that reached
the area but did not award the chest is a useful native control.

Count directed **native room crossings while carrying**. Same-room subroom
moves count zero; a real detour counts each crossing. Where the three-crossing
limit applies, add three-versus-four and reverse-route tests. Keep Crash, Magic,
enemy projectile acquisition, and named exceptions in Advanced even if the
carry is short. Check the [current rollout boundary](standard-carry-seed-replay.md);
a cap staged in a test does not mean the production rule is enabled everywhere.

### B. A room visit is reachable through either compartment, but its exits are not

A native room can be split into logical AP compartments. If two proven
compartments set the same native visit bit, list the extra compartment in the
owning room's `room_sanity.additional_visit_compartments`. The loader joins them at a terminal
check region. Do not connect the compartments to one another just to make the
visit visible. That would also let the player use unrelated exits.

The [RoomSanity tests](../test/test_room_sanity_reachability.py) demonstrate the
pattern: either valid compartment can award the **same** visit, the check ID and
native bit stay unique, and the one-way approach stays one-way. An exact chest
on one side remains separate. If all you know is the native room number, consult
the [placement crosswalk](source-compartment-crosswalk.md) and leave the side
unknown until the geometry or a real run establishes it.

### C. A Phone route becomes available too early

For the [Chalk Phone route](../data/phone_logic.json), distinguish a charge-free
return to Central Circle from summoning helpers to cross a real obstacle.
Summoning requires the Phone and an independently reachable repeatable Goal
Game **before** the gated check. Add a negative case where the only refill is
behind that same gate. Do not turn batteries into progression or assume helpers
can supply a copy ability.

The [Phone traversal tests](../test/test_phone_traversal.py) cover the summon
requirements, and the [Phone return tests](../test/test_phone_return.py) verify
that an eligible room can return with no charge without granting Hub Connections
or opening a locked mirror. A return edge belongs to movement, not the refill
rule.

## 4. Verify without changing the problem

- Test the reported success and its negative control at the exact endpoint.
  Preserve unrelated entrances, reverse directions, check IDs, and option modes.
- Read the generation diagnostic. A check that fails even with all inventory
  points to source eligibility, a missing directed route, or another modeled
  requirement. A check reachable with all inventory but not from placed
  progression points to placement or a cycle. Do not fix the latter by widening
  a physical route, or the former by moving items around a nonexistent path.
- Use the compiled-rule tests, not a source hash manifest. For a source grant
  change, check more inventory cannot invalidate a reachable path; the
  [monotonicity tests](../test/test_supported_source_monotonicity.py) cover the
  known caching failure. See [on-demand reporting](supported-source-monotonicity.md)
  if you need to inspect the full compiled inventory.
- Run the affected focused tests and a real generator/Tracker replay. Then check
  relevant mode and option boundaries, not just one favorable seed.

```sh
python -m pytest -q worlds/kirbyam/test/test_generation_diagnostics.py worlds/kirbyam/test/test_standard_carry_rollout_matrix.py
python -m pytest -q worlds/kirbyam/test/test_room_sanity_reachability.py worlds/kirbyam/test/test_phone_traversal.py worlds/kirbyam/test/test_phone_return.py
```

In the fix PR, record **what was observed**, **what now changes in logic**,
**where it applies**, and **what is still unproven**. Preserve old traces as
historical evidence; do not make old seed support a condition of fixing current
logic.

