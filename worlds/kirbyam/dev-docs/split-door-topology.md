# Split-room native door crosswalk

These matches combine the SHA-1-pinned retail tile records with named
compartments. They identify ports, not every ability or approach allowed
by generation.

## Rainbow and Moonlight

- Rainbow 1-02 (106) has two right-edge doors. The upper trigger (76,3)
  lands at (4,4) in 1-03 upper, whose exit heads to 1-04. The lower
  trigger (76,7) lands at (4,9) in 1-03 lower, whose exit heads to 1-06.
  The [room layout](https://wikirby.com/wiki/Rainbow_Route_-_Room_3)
  distinguishes the two one-way corridors. Neither port creates a return.
- Rainbow 1-17 (174) has two left-edge doors into 1-18 (173). The upper
  trigger (1,10) lands at (30,11) in `ROOM_1_18_UPPER`, whose strict
  exit heads to 1-20 (native 172). The lower trigger (1,15) lands at
  (30,16) in `ROOM_1_18`, whose strict exits head to 1-19 (native 175)
  and Cabbage Cavern - Room 11 (native 508).
- Moonlight 2-20 (149) enters Goal Room 2 (148) through either the ordinary
  mirror (2,18) to (59,13), or the bottom current at x=0–1 and y=26–29 to
  (60,19). Keep all eight current cells, not just one representative tile.
  The [room layout](https://wikirby.com/wiki/Moonlight_Mansion_-_Goal_2)
  places the bottom arrival in a different pocket. Neither of these
  records is the upper-left arrival from 2-18, and arriving in this room
  doesn't itself prove the Goal Game check.

## Mustard cannon and Batafire

- From 4-12, the [ordinary controller witness](phone-mustard12-lower-evidence.json)
  enters native 323 at (472,616.996) pixels. This agrees with configured
  arguments (30,39) from trigger (6,15). The other door (1,8) lands at
  (13,36), the left corridor to the fuse and its cannon. The
  [room layout](https://wikirby.com/wiki/Mustard_Mountain_-_Room_13)
  distinguishes it from the ordinary route through Batafire. This
  identification does not impose the Phone on either route.
- Native room 300 is split left/right. Its two boss doors at (3,2) and
  (12,2) match the left and right corridors and preserve two distinct
  spawns in the boss room. The
  [room layout](https://wikirby.com/wiki/Mustard_Mountain_-_Room_14)
  independently describes the two sides and distinct doors.
- The previous room's cannon route is not the ordinary 323→300 mirror
  just because the native IDs match. The production CANNON_LEFT graph
  identifies the cannon as a separate, fuse-gated approach; this audit
  does not use the ordinary mirror as evidence for carrying an ability
  along the cannon route.

## Candy Constellation Room 13

Two 9-12 (402) doors reached a single AP region for native 419, so either
arrival could appear to grant the other route. The
[room layout](https://wikirby.com/wiki/Candy_Constellation_-_Room_13)
separates the upper corridor to Warp from the lower corridor to Chest 3.
The native upper trigger (40,3) arrives at (3,4), with the Warp door
at (73,2). The lower trigger (40,28) arrives at (3,15), with the Chest 3
door at (73,15). The solver now has one AP region per corridor with no
link between them. Both can award the same Room Sanity bit via a
terminal shared check; neither gains the other's exit. The separate
9-12 chest rule is unchanged. No new native transition is installed.

## Retired legacy shortcuts

The old region data included 16 compiled cross-room edges that did not
have a corresponding directed native destination. Nine came from the
Carrot 5-13 legacy placeholders, six from Olive 6-05 placeholders, and
one from the tutorial. The decision uses both positive native exits
and the known transition objects, not just the absence of a candidate
for an individual pair.

- Native 734's ordinary mirrors link to 719 (5-07) and 720 (5-14).
  The tile/object review and the [room layout](https://wikirby.com/wiki/Carrot_Castle_-_Room_13)
  agree. Native 600 heads to its boss, 716 heads to Warp, and 731 has
  the chest-room mirror and the Warp Star to 222. Those rooms still
  have separate ingress from 5-11, 5-17, or 5-18 respectively. Preserve
  both real arrivals and their current checks.
- Native 132 has two doors into 133; 133 has no reciprocal door into
  132. Its surface exit to 134 is one-way, and the two known mirrors
  go to 134 or 827. Native 800 is entered via 821 and exits to 822,
  not room 133. Preserve the separate 827 cannon return and its rule.
- Tutorial native 803 goes forward to 804 with no return door into 803.
  The [tutorial layout](https://wikirby.com/wiki/Labyrinth_Entrance_Stage)
  also separates the one-way first room from the interconnected
  second and third rooms. Keep both directions between the latter.

This removes solver paths only; it changes no retail door, location ID,
or check ownership. The supported forward directions remain.

## Peppermint Palace Room 10

The [three existing native witnesses](ordinary-229-source-carrier-contract.md#independent-normal-approaches-common-boundary)
justify separate ingress channels. Left trigger (16,4) arrives at (17,29)
for the left food and 1-Up pockets; middle (22,4) arrives at (23,29) for
the Warp; right (28,4) arrives at (29,29) for the Spray Paint chest.
The same physical visit check is available from all three via a sink.
An arrival does not inherit a shortcut or the other channel's checks.
No claim is made that a different route between channels is impossible.
