# Peppermint 7-09: carry cutoff and actual supply

This audit is for the **metal** 1-Up chest `3960571` (`metal_228_chest`,
native template `0x088C046C`, flag 30), not its neighboring rope chest or
Peppermint 7-10. The
[paired test](../test/test_peppermint_709_carry_replay.py) replays actual filled
placements in generation and Tracker, then temporarily requests the limit for
this target alone during fresh generation. No runtime flag was enabled.

## Which routes actually qualify

| Scope | Source and carry |
| --- | --- |
| Short route | Original defeated n210 Bonkers `0x088BF730`, direct parent, gives Hammer when the seed preserves it. The controller proof takes n210 `(15,2)` → n205 `(10,19)`, then n205 `(44,2)` → n228 `(26,29)`. Two crossings, no n209 detour. Witness SHA-256 `4fbd43e33801e1f10da5b2b55ad1c0d1e95b67da6612b0a52f7dff56a024a65e`. |
| Joint itinerary | Same finite n210 Bonkers, but n210 → n205 → n209 → n205 → n228 after acquisition. Four crossings. The separate n209 award and return do not reacquire Hammer or make n210 repeatable. |
| Long fallback | Fixed Copy Ability Room n970 Hammer statue `0x088D5FA0`, not a live world statue using the same table key. The reviewed joint itinerary goes n970 → n801 → n290 → n210 lower → n227 → n204 → n203 → n205 → n209 → n205 → n228. Ten crossings; the archive still needs the separate Copy Ability Room access and applicable routing items. |

The final [native metal witness](ordinary-228-joint-hammer-acceptance.json)
starts from the n228 lower arrival. The exact dry right-facing swing near
`(409.926,392.996)` opens F5 `(27,23)` and `(27,24)`. Continue under the
partition and up the far-right shaft to open template `0x088C046C`
at `(480,200)`. Leave the two closing Bomb switches alone. No new native
proof or AP acknowledgment resulted from the generator audit.

## Generation and archived placements

All eight unmodified samples generated and reached every check and the goal
in both generation and reconstructed Tracker. The same profiles with a
temporary cap gave the following results:

| Profile | Actual result with the cap |
| --- | --- |
| Off `105100`, keys off | Generates using direct Bonkers Hammer. |
| Shuffle `105100`, keys off/on, 0%, Minimal | Both generate. Without the cap, Bonkers gives Spark and only the n970 fallback qualifies. The existing logic-aware roster repair restores Hammer when the cap is active. |
| Completely Random `517`, keys on, 0%, Full | Fails before archive: Bonkers is one finite 25-way draw and does not guarantee Hammer. |
| Completely Random `1197`, keys off, 100%, Minimal | Fails the final safety audit before archive. Only this chest is unavailable even with all inventory. |
| Shuffle `1197`, keys on, 100%, Minimal, fixed statues | Bounded source-assignment search refuses this target. With the cap off, fixed n970 Hammer still works; the short Bonkers grant is suppressed. |
| Completely Random `517` and `1197`, with miniboss randomization off | Both restored controls generate and agree with Tracker. The native parent preserves its Hammer even at 100%; those options are not equivalent to default randomized minibosses. |

On **unchanged archived placements**, restricting this one chest loses only
`3960571` in each Shuffle profile. It loses **24 checks and the goal** in
Completely Random `517`; Completely Random `1197` loses **three checks
and the goal**. In each case Tracker agrees, and allowing ten crossings in
this isolated replay restores the original results. This is not a claim
that fresh generation strands that same set. Leave the production cap
off: five successful capped controls do not make the three newly refused
profiles safe.

## Next exact playtest: a randomized permanent statue

The closest statue room in the reviewed [native tile door](native-tile-door-inventory.json)
and [object transition](native-object-transition-review.json) census is n290,
at three crossings in the room-only graph. Its two fixed grants are Ice and
Cupid, so the following trial is **only** a candidate for randomized
statues. The census does not certify that the connecting compartments are
traversable with Hammer.

1. In a real live-random-statue seed, start Normal from independently
   reachable n290 and obtain Hammer from the actual permanent statue
   `0x088C0ED0` at `(96,48)` by retouching. Keep the actual grant and
   any required permission separate from starting equipment.
2. Keep Hammer through n290 `(1,8)` → n210 lower `(27,49)`. Verify the
   lower arrival can reach n210 `(15,2)` while retaining Hammer. Record any
   required combat or scroll release separately; do not take a new enemy
   copy to get past it.
3. Take n210 `(15,2)` → n205 `(10,19)` and the witnessed dry bypass to
   n205 `(44,2)` → n228 `(26,29)`, without visiting n209. Reproduce the
   dry Hammer strike and verify the exact chest flag, recording AP delivery
   separately if it occurs.

This trial could cover enemy-suppressed profiles with a randomized
statue that supports Hammer, not 100% fixed statues. The latter still needs
a verified independent no-enemy route or a separately scoped policy
decision, not a fictitious local grant or a timing change.
