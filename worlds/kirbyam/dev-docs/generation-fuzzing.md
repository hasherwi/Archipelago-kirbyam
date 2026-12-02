# KirbyAM generation fuzzing

KirbyAM uses the pinned
[Archipelago-fuzzer](https://github.com/ionium-ap/Archipelago-fuzzer) to search
for failures caused by random option combinations. This complements, but does
not replace, `worlds/kirbyam/test/fuzzer.py`: that helper checks malformed
client/protocol inputs, while this tool runs Archipelago world generation.

The third-party source is vendored under
`tools/third_party/archipelago_fuzzer/`. Its exact upstream commit, original
checksum, one documented compatibility field, vendored checksum, and MIT
license are recorded beside it. The launcher verifies the vendored checksum
before executing the source.

## Local run

Install the normal CI dependencies and initialize settings as described for
the unit-test suite, then run from the repository root:

```shell
python tools/run_kirbyam_generation_fuzz.py --runs 100
```

The launcher defaults to at most four workers, a 60-second per-generation
timeout, KirbyAM only, and `--skip-output`. The existing deterministic
generation integration test covers patch/archive output. Note that upstream's
`--skip-output` skips upstream's final accessibility assertion. KirbyAM's
all-check audit runs in `stage_pre_output` before that early return, so it still
rejects unreachable enabled Kirby checks in fuzzer runs, including minimal
accessibility. To include archive output and upstream's accessibility assertion
in a deeper local fuzz run, pass `--with-output`.

The launcher is intentionally not part of the default pytest or pre-commit
commands. It is stochastic and substantially more expensive than a focused
unit test.

## Mixed-world generation

`python -m tools.run_kirbyam_mixed_fuzz` runs twelve KirbyAM + APQuest cases
and one fixed regression case where two Kirby players share an Ability ItemLink
while APQuest remains outside the group. The linked case checks joint completion,
full check accessibility, and group membership. It also checks that the archive
records both cross-game placements and placements of shared progression abilities.
Each case saves exact player YAML, seed, replay command, and generation log.
Any failed mixed-world case fails the run.

## Results and failure policy

Archipelago-fuzzer writes `fuzz_output/report.json` and stores the YAML and log
for failures, timeouts, and ignored option errors below `fuzz_output/`. The
launcher also writes `fuzz_output/metadata.json` with the Archipelago commit,
pinned fuzzer revision, Python/platform details, arguments, and subprocess exit
code.

By default, the launcher fails when any generation fails or times out. It also
fails when an `OptionError` is reported as ignored. `--allow-ignored` exists for
deliberate investigation only and is not enabled in CI.

CI enables four narrow classifications. They leave the pinned fuzzer's raw
report unchanged, never count a rejection as successful generation, and do
not relax the production guard. A classifier requires one versioned terminal
rejection record from the production guard. It checks the rejection kind,
stage and seed against the independently logged roll and typed terminal
exception. Early reviewed source rejections log a human-readable stage message
without a duplicate stack trace, leaving exactly one terminal traceback to
inspect. Renaming a helper or changing a diagnostic sentence does not change
the verdict. The saved reproducer must parse as a single Kirby player with a
Kirby options mapping and match the logged player name; its original bytes are hashed. Weighted
options are read from the roll, not inferred from the YAML.

**Minimal placed progression** (`--classify-minimal-rejections`) requires:

- A unique case ID from the raw report with a matching terminal error in its log.
- Exactly one terminal `KirbyAmCheckAccessibilityError` traceback through the
  final `stage_pre_output` guard, without chained or grouped exceptions.
- Logged, actually rolled options for one Kirby player selecting Minimal.
- No unfilled checks and no checks unreachable with all inventory.
- A nonempty exact list of checks stranded by the actual placed progression.

**Room 4-16 source exclusions** (`--classify-room16-rejections`) cover exact
unsupported Room 4-16 profiles and isolated source exclusions with a
reconstructed source policy. The isolated exclusion can qualify under Full
or Minimal accessibility. A Room 4-16 source exclusion **plus another check
stranded by placement** stays red under both settings: the source proof does
not explain the additional failure.

**Fixed Shuffle roster shortages** (`--classify-shuffle-roster-rejections`)
require proof that the rolled roster cannot satisfy the required source
constraints. Running out of search attempts is not proof of a shortage.

**Unsupported options** (`--classify-unsupported-options`) separately accounts
for the exact Full Completion profile with Completely Random abilities and
100% No Ability weight, only when replaying the production option guard
reproduces the logged rejection. Other ignored option errors remain failures.

Missing or mismatched evidence, timeouts, and unclassified failures stay red.
The launcher writes `classified_outcomes.json` in a fixed schema alongside the
raw artifacts (when any of the four classifiers is enabled), regardless of
which flags are enabled. All four booleans are present; ignored option errors
belong only to the separate `unsupported_options` results. The file includes
case IDs, seeds, actual options, artifact hashes, and diagnostic details
such as stranded checks and reasons for unclassified failures.

At least **50% of all attempts must still succeed** when this policy accepts
rejections. This is a generation-success regression tripwire, not a universal
seed guarantee. An all-rejected batch stays red. Before random fuzzing, CI also
runs the deterministic 36-case output/rejection matrix: three randomization
modes, two gating settings, full/minimal, and three source/option profiles.
All full cases and at least one known safe minimal archive for each mode/gating
pair must actually generate and pass independent fresh-state all-check audits.
Rejected cases must stop before archive output. This preserves both playable
output coverage and deliberate safety-rejection coverage.

Archipelago-fuzzer 0.6.2 does not expose a master RNG seed. A failing YAML and
log are therefore the primary reproducer. Copy only the `.yaml` files from one
finding into an otherwise empty directory, then run:

```shell
python tools/run_kirbyam_generation_fuzz.py --sample-from path/to/replay-yamls --runs 20
```

Do not point `--sample-from` directly at a finding directory that also contains
the `.log` file; the upstream tool treats every file in that directory as a
sample. When a bug is confirmed, reduce it to a deterministic regression test
rather than relying on an automated fuzz run to rediscover it.

## CI

`.github/workflows/kirbyam-generation-fuzz.yml` runs separately from the unit
test matrix. It runs for every pull request and is also manually dispatchable
on one Ubuntu / Python 3.13 runner. The workflow always uploads `fuzz_output/`,
including when the launcher fails. Repository branch-protection settings decide
whether this workflow is a required pull-request check.

## Health-pair constraints

The default launcher passes `tools/kirbyam_generation_fuzz_meta.yaml` to the
unchanged pinned fuzzer. Its triggers preserve the randomly chosen minimum HP
and draw maximum HP from the supported `[minimum, min(minimum + 4, 10)]`
interval. Thus it exercises all supported pairs without treating intentionally
invalid combinations as generation bugs. Deterministic tests separately cover
every supported pair and invalid-pair rejection. `--sample-from` bypasses this
metadata so saved reproductions, including invalid user YAML, are not rewritten.


## Reviewed safety rejections on PR #1051

[Run 42519129270](https://github.com/hasherwi/Archipelago-kirbyam/actions/runs/42519129270)
tested merge `ca7aee9097cf574878af1e589fb3bd604313f507` for published head
`5a01bb955db1cf8d781491979922605364eedf1e`. It reported 395 successful
generations, 105 failures, no timeouts, and no ignored cases. Review of every
saved YAML/log pair found that all 105 were minimal placed-progression
rejections with no unfilled or all-inventory-unreachable checks. These were
unsafe seeds correctly rejected, not 105 playable outputs or source failures.
`generation-fuzz-42519129270-audit.json` retains per-case seeds, counts, hashes,
and original artifact provenance. The exact original case 1 YAML and seed
271418054 are pinned in regression tests; an independent sweep reproduces its
44 stranded checks while the selected goal remains beatable.

The default strict launcher still returns failure on those raw artifacts.
Only the explicit, evidence-checked CI classification accepts the batch as a
successful safeguard test. Starting Stone/Burning, source filtering, final
all-check validation, and native traversal rules remain unchanged.

## Exact replays from the 2,000-seed PR #1170 sweep

The original sweep rejected 33 profiles: 30 reviewed Standard Shuffle roster
shortages and three unsupported 100%-No-Ability Room 4-16 profiles. Replaying
the 33 original player YAMLs and generation seeds after the Cabbage short
routes and the count-preserving exchange recovered three cases. The other 30
still exited at source planning: 27 reviewed Shuffle shortages and three
unsupported Room 4-16 profiles. No placement failure recurred in this subset.
The 1,967 previously passing profiles were not rerun in this replay.

| Case | Generation seed | Repaired outcome |
| --- | --- | --- |
| 319 | 453082770 | 395 checks and the goal; move the statue's Missile grant to the enemy roster by exchanging it for the unused Metal Guardian grant. |
| 736 | 4609340 | 140 checks and the goal; the Cabbage upper-peg alternate removes the original source cut without a cross-pool exchange. |
| 1162 | 719313998 | 140 checks and the goal; same upper-peg source cut, no cross-pool exchange. |

The focused CI unit suite now generates these actual archives, reconstructs
their Tracker reachability, and checks that the starting source-policy seed,
combined copy roster, and number of Normal enemy grants are unchanged by
repair. The paired control for case 493 (seed 361512893) omits only the
new n707 Hammer alternative and recovers the prior genuine shortage: two
Missile grants cannot serve three distinct enemy-source demands, so no
archive is emitted. With the verified Hammer alternative, the same seed
now reaches all 140 checks and the goal in generation and Tracker.

### Post-exchange audit and count-preserving recovery

Of the 27 remaining Standard Shuffle rejections in that replay, 19 had no
eligible one-for-one statue trade under the existing donor protection. The
other eight had 212 eligible pairs. The original prioritized list contained
86 pairs, all still short. A relaxed route check proved insufficiency for
203 of the 212 pairs, including all 31 for seed 361512893 before the n707 Hammer route. It did not prove
the other nine pairs impossible; those were spread across five seeds. The
bounded assignment search found a valid assignment for each of those five:

| Case | Generation seed | Enemy source ↔ world statue | Checks |
| --- | --- | --- | --- |
| 832 | 507329131 | BOMBER ↔ 353905 | 395 |
| 998 | 268481217 | PARASOL_OBJECT ↔ 3538FE | 395 |
| 1050 | 810510492 | PARASOL_OBJECT ↔ 353900 | 140 |
| 1657 | 444917797 | MOLEY_LARGE_ROCK ↔ 353903 | 140 |
| 1665 | 515330527 | NODDY ↔ 353903 | 140 |

Each replay preserves its source-policy seed, total grant counts, and Normal
enemy count. Generator and reconstruction of the actual archive agree on
every enabled check and the goal. Standard Shuffle still performs at most
one cross-pool swap per seed. After the original prioritized pairs, search
at most eight additional candidates that lack a capacity proof against
them. This does not introduce a fallback in other modes or change world
geometry, slot format, Normal enemy counts, or the global carry limit.

Generation diagnostics now report post-exchange cuts, eligible donor count
and actual bounded search attempts. A cut on the original roster is not
enough to classify a failed attempt on a viable changed roster: that case
is reported as an unresolved assignment search, not a proven shortage.
These claims are limited to existing reviewed routes and the current
one-exchange rules; they do not rule out an untested physical alternative
or a different future trade policy.

### Bounded fallback for a missing statue grant

When ordinary repair leaves exactly one blocked target, no shortage has
been proved, and the existing base-catalog retry does not find a valid plan,
the full-catalog search can try one legal
enemy-to-statue grant trade. Candidate ranking favors a grant absent from
the statue pool that could supply a reviewed alternative for a still-blocked
target. The relaxed route check only ranks candidates; it neither opens
a route nor proves a shortage. At most four pairs get 192 assignment
evaluations each. Each attempt starts from the original draw, never from
an earlier exchange. The existing route checks and final accessibility
audit must pass.

Hosted case 201 (seed 699772543) now generates without rerolling. In this
replay an enemy Burning grant and statue Laser grant trade pools. The
combined roster is unchanged, and both generation and Tracker reach all
140 addressed checks and the goal from the actual archive.

### Exact Rainbow alternatives

With the two fixed-grant Rainbow witnesses added, 14 of the 33 previously
rejected seeds emitted valid archives. Six newly recovered seeds were
715703492, 522747909, 775079648, 730109096, 262213361, and 706334309.
All six reached every addressed check and the goal in the Generator and
in Tracker reconstructed from the generated archive. Suppressing only the
native 176 Hammer witness made all six reject again; suppressing only the
native 141 Smash witness did not. The Smash witness is independently
covered by concrete Generator/Tracker archives and provides a different
qualified access route, but was not responsible for these six recoveries.
Sixteen reviewed Shuffle roster shortages and three unsupported Room 4-16
profiles remained in this replay. This is the original failure subset, not
a rerun of the 1,967 previously accepted profiles.

### Preserve earlier repairs when adding a new reviewed alternative

The original same-room Sir Kibble Smash route is a separate Standard
alternative for Peppermint 7-19. New OR routes can change the order of a
bounded source search, even though they cannot invalidate a previously
valid assignment. Standard Shuffle searches the complete catalog first.
Only if it cannot resolve the search and has no proved cut does it make a
second bounded pass that omits explicitly marked additive witnesses from
the candidate search. The second pass can propose assignments; it cannot
reject a world or prove a shortage. Every proposed repair is validated
against the full catalog before fill and the final all-check audit. It
does not reroll or change the number of cross-pool exchanges.


Replaying the original 33 failures after the Moonlight Hammer and local
Peppermint Smash additions yields 24 archives, five reviewed roster
shortages, three unsupported Room 4-16 profiles, and one unresolved
bounded source search (case 1418, seed 314579376). All earlier rescued
profiles still generate. The unresolved seed was already rejected; it is
not now classified as a proved shortage. The 1,967 originally accepted
profiles were not part of this replay.



The subsequent exact n175 Giant Rocky-to-Throw witness recovers archived
case 1418 (seed 314579376). The original policy seed 7396662723830368474
is retained and the count-preserving exchange, BANG_BANG with the
STATUE:35390C world statue, is verified in the archive. Reconstruction in
Tracker reaches all 140 filled checks and the goal, including native check
3960583; removing only that witness reproduces the original unclassified
bounded search failure. This is an archived-case replay, not a new full
2,000-seed run.



A later one-crossing native Sparky Burning alternative removes the old
Goal 1 obligation from the Hammer/Smash/Stone capacity proof for archived
CI case 2 (seed 831451984). This does not produce an archive: source planning
still exhausts 640 candidates without a new impossibility proof, even
though the initial Sparky already assigns Burning. Omitting only the new
witness reproduces the old four-family/three-slot proof. Cases 86 and 1837
still have three enemy Burning/Missile/Smash grants for four independent
targets; the Goal 1 family now correctly includes either MASTER_HAND or
SPARKY. No scheduler, planner budget, or error-label change is involved.
The same short witness does recover hosted case 210 (seed 591143686):
Generator and Tracker each clear all 395 checks and the selected goal.
The fixed source assignment remains based on policy seed 412849140287264548,
with Sparky set to Burning and the separate Master Hand set to Laser.
Same-pool swaps preserve all ability counts; no cross-pool exchange is
needed. Removing the short route restores the old Hammer/Smash/Stone cut.


The upper Batty Smash witness changes archived case 498 (seed 544068596)
without rescuing it. Before the witness, one enemy Missile must cover
both the n707 Waddle Doo path and the n708-to-743 Golem path. Afterward,
there are still only three eligible enemy Burning/Missile/Smash copies
for four independent required families: n141 reverse Flamer, n216
Sir Kibble, n557 Master Hand or Sparky, and n707 Waddle Doo or Batty.
No cross-pool trade is eligible. The exact generated replay remains a
reviewed roster shortage in both cases; no archive is published.


The separate three-crossing first Rocky Hammer witness subsequently
recovers archived cases 86 and 1837 (seeds 713084401 and 2847381).
Each generated archive and Tracker reconstruction reaches all 140 checks
and the selected goal; the final Rocky grant is Hammer, with no cross-pool
trade, and the exact n554 landing is independently reachable. Omitting
only the Rocky route restores the proved shortage. Case 210 still
generates, and case 2 remains unresolved rather than proved short.
Case 1418 still reaches all 140 checks with the same Giant Rocky Throw
and exchanged statue; the now-preferred enemy donor is BOXIN rather than
BANG_BANG. The source roster, not the donor ordering, remains invariant.

The Rocky witness removes Goal 1 from the current joint cut in archived
case 498, but n708-to-743 Dead End takes its place. The three enemy
Burning/Missile/Smash copies still cannot cover four separate families:
n141 reverse Flamer, n216 Sir Kibble, n707 Batty or Waddle Doo, and
n708-to-743 Dead End Golem. There are no eligible exchanges and no archive
is produced. This does not undo the Batty or Rocky route evidence.
