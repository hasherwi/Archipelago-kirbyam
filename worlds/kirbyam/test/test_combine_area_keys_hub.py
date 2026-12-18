"""Unit and integration tests for combining Area Keys and Hub Connections (Issue #1153)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock, patch

from BaseClasses import CollectionState
from Fill import distribute_items_restrictive
import pytest
from test.general import call_all, gen_steps, setup_multiworld  # type: ignore[attr-defined]

from . import patch_client_loggers  # noqa: F401
from .. import KirbyAmWorld, runtime_session as runtime
from ..area_keys import (
    COMBINED_HUB_CONNECTION_EXCLUDED_ITEM_IDS,
    COMBINED_HUB_CONNECTION_LABELS_BY_AREA_ID,
    COMBINED_HUB_CONNECTION_TO_AREA_KEY_LABEL,
    COMBINED_HUB_DOORS_BY_AREA_ID,
    combined_hub_door_mask_for_area_id,
    combined_hub_progress_mask_for_area_id,
    effective_hub_connection_item_label,
)
from ..check_accessibility import validate_all_checks
from ..client import (
    _AREA_KEY_ITEM_ID_TO_AREA_ID,
    _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX,
    KirbyAmClient,
)
from ..client_delivery import DeliveryConfig, DeliveryContext, _dispatch_offer_write
from ..completion import (
    REQUIRED_ITEMS,
    ownership_complete,
    required_completion_item_ids,
    required_completion_items,
)
from ..data import LocationCategory, data as kirby_data, format_entrance_label
from ..options import Goal, KirbyAmOptions
from ..receipts import receipt_key
from ..rom import (
    AREA_KEYS_CONFIG_OFF,
    AREA_KEYS_CONFIG_ON,
    AREA_KEYS_CONFIG_ROM_OFFSET,
    COMBINED_AREA_KEY_HUB_CONFIG_BIT,
    RANDOM_STARTING_MIRROR_CONFIG_BIT,
    STARTING_RAINBOW_ROUTE_KEY_CONFIG_BIT,
    write_tokens,
)
from .test_rom_tokens import _DummyPatch
from ..tracker import validate_tracker_option_binding


_RAINBOW_ROUTE_HUB_LABELS = frozenset({
    "Rainbow Route East - Hub Connection",
    "Rainbow Route South - Hub Connection",
    "Rainbow Route West - Hub Connection",
    "Rainbow Route North - Hub Connection",
})

_SHORTCUT_EDGES: tuple[tuple[str, str, int, tuple[str, ...]], ...] = (
    # Area 2 (1 direct Central Circle shortcut)
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
        "REGION_MOONLIGHT_MANSION/ROOM_2_HUB",
        2,
        (),
    ),
    (
        "REGION_MOONLIGHT_MANSION/ROOM_2_HUB",
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
        2,
        ("Rainbow Route - Area Key",),
    ),
    # Area 3 (3 shortcuts: 2 direct + 1 chained via RR South)
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_2",
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_2",
        3,
        (),
    ),
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3",
        3,
        (),
    ),
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_1",
        3,
        (),
    ),
    # Area 4 (chained via RR North; no direct Central Circle mirror)
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4",
        "REGION_MUSTARD_MOUNTAIN/ROOM_4_HUB",
        4,
        (),
    ),
    (
        "REGION_MUSTARD_MOUNTAIN/ROOM_4_HUB",
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4",
        4,
        ("Rainbow Route - Area Key",),
    ),
    # Area 5 (chained via RR West; no direct Central Circle mirror)
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_3",
        "REGION_CARROT_CASTLE/ROOM_5_HUB",
        5,
        (),
    ),
    # Area 6 (chained via Cabbage Cavern East; no direct Central Circle mirror)
    (
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_1",
        "REGION_OLIVE_OCEAN/ROOM_6_HUB",
        6,
        (),
    ),
    # Area 7 (2 shortcuts: East direct + West intra-hub)
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
        "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_1",
        7,
        (),
    ),
    (
        "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_1",
        "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_2",
        7,
        (),
    ),
    # Area 8 (chained via Cabbage Cavern West; no direct Central Circle mirror)
    (
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3",
        "REGION_RADISH_RUINS/ROOM_8_HUB",
        8,
        (),
    ),
    # Area 9 (1 direct Central Circle upper-platforms shortcut)
    (
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE_UPPER_PLATFORMS",
        "REGION_CANDY_CONSTELLATION/ROOM_9_HUB",
        9,
        (),
    ),
)


def _all_placed_item_names(mw: Any, player: int = 1) -> list[str]:
    names = [item.name for item in mw.itempool if item.player == player]
    names.extend(
        loc.item.name
        for loc in mw.get_locations(player)
        if loc.item is not None and loc.address is not None
    )
    return names


def test_combine_area_keys_hub_default_off_and_inactive_without_area_keys() -> None:
    """Default off preserves separate items; enabling without Area Keys stays inactive."""
    assert KirbyAmOptions.type_hints["combine_area_keys_and_hub_connections"].default == 0
    assert len(COMBINED_HUB_CONNECTION_EXCLUDED_ITEM_IDS) == 11
    assert effective_hub_connection_item_label("Olive Ocean - Hub Connection", combined=False) == (
        "Olive Ocean - Hub Connection"
    )
    assert effective_hub_connection_item_label("Olive Ocean - Hub Connection", combined=True) == (
        "Olive Ocean - Area Key"
    )
    assert effective_hub_connection_item_label("Rainbow Route East - Hub Connection", combined=True) == (
        "Rainbow Route East - Hub Connection"
    )

    mw_default = setup_multiworld(KirbyAmWorld, seed=115301, options={})
    world_default = cast(KirbyAmWorld, mw_default.worlds[1])
    assert not world_default._combine_area_keys_and_hub_connections_enabled()
    placed_default = set(_all_placed_item_names(mw_default))
    for labels in COMBINED_HUB_CONNECTION_LABELS_BY_AREA_ID.values():
        for label in labels:
            assert label in placed_default

    mw_no_keys = setup_multiworld(
        KirbyAmWorld,
        seed=115302,
        options={"area_keys": 0, "combine_area_keys_and_hub_connections": 1},
    )
    world_no_keys = cast(KirbyAmWorld, mw_no_keys.worlds[1])
    assert not world_no_keys._area_keys_enabled()
    assert not world_no_keys._combine_area_keys_and_hub_connections_enabled()
    placed_no_keys = set(_all_placed_item_names(mw_no_keys))
    for label in COMBINED_HUB_CONNECTION_TO_AREA_KEY_LABEL:
        assert label in placed_no_keys


def test_combine_area_keys_hub_pool_and_big_switches_separate() -> None:
    """Combined mode removes only the 11 Area 2-9 Hub Connections while keeping Rainbow Route and Big Switches."""
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=115303,
        options={"area_keys": 1, "combine_area_keys_and_hub_connections": 1, "random_starting_mirror": 1},
    )
    world = cast(KirbyAmWorld, mw.worlds[1])
    assert world._combine_area_keys_and_hub_connections_enabled()

    all_owned = set(_all_placed_item_names(mw)) | {
        item.name for item in mw.precollected_items[1]
    }
    for absorbed_label in COMBINED_HUB_CONNECTION_TO_AREA_KEY_LABEL:
        assert absorbed_label not in all_owned
    for rr_label in _RAINBOW_ROUTE_HUB_LABELS:
        assert rr_label in all_owned
    assert "Rainbow Route Room 01 - Hub Connection" in all_owned

    big_switch_ids = {
        loc.location_id
        for loc in kirby_data.locations.values()
        if loc.category == LocationCategory.HUB_SWITCH
    }
    big_switch_locs = [loc for loc in mw.get_locations(1) if loc.address in big_switch_ids]
    assert len(big_switch_locs) == 15
    assert all(not loc.locked for loc in big_switch_locs)


def test_combine_area_keys_hub_shortcut_logic_and_100_percent_ownership() -> None:
    """Every Area 2-9 Area Key grants its area entry and all associated hub shortcuts in logic."""
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=115304,
        options={
            "area_keys": 1,
            "combine_area_keys_and_hub_connections": 1,
            "random_starting_mirror": 0,
            "goal": Goal.option_full_completion,
        },
    )
    world = cast(KirbyAmWorld, mw.worlds[1])
    area_key_label = {
        2: "Moonlight Mansion - Area Key",
        3: "Cabbage Cavern - Area Key",
        4: "Mustard Mountain - Area Key",
        5: "Carrot Castle - Area Key",
        6: "Olive Ocean - Area Key",
        7: "Peppermint Palace - Area Key",
        8: "Radish Ruins - Area Key",
        9: "Candy Constellation - Area Key",
    }

    for src, dst, area_id, extra_items in _SHORTCUT_EDGES:
        edge = mw.get_entrance(format_entrance_label(src, dst), 1)
        owned_without_key = set(extra_items)
        without_key = SimpleNamespace(
            has=lambda name, _p, owned=owned_without_key: name in owned,
            can_reach_region=lambda _reg, _p: True,
        )
        assert not edge.access_rule(cast(Any, without_key)), (
            f"{edge.name} should stay locked without Area {area_id} Key"
        )

        owned_with_key = owned_without_key | {area_key_label[area_id]}
        with_key = SimpleNamespace(
            has=lambda name, _p, owned=owned_with_key: name in owned,
            can_reach_region=lambda _reg, _p: True,
        )
        assert edge.access_rule(cast(Any, with_key)), (
            f"{edge.name} should unlock with Area {area_id} Key"
        )

    # Rainbow Route's 4 Hub Connections stay separate even with Rainbow Route - Area Key precollected.
    rr_east = mw.get_entrance(
        format_entrance_label(
            "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
            "REGION_RAINBOW_ROUTE/ROOM_1_HUB_1",
        ),
        1,
    )
    base_state = CollectionState(mw)
    assert not rr_east.access_rule(base_state)
    with_rr_east = base_state.copy()
    with_rr_east.collect(world.create_item("Rainbow Route East - Hub Connection"), prevent_sweep=True)
    assert rr_east.access_rule(with_rr_east)

    # 100% completion item requirement drops the 11 absorbed shortcuts and keeps all 8 Area Keys + 4 RR Hub Connections.
    combined_items = required_completion_items(combined_area_keys_hub=True)
    assert len(REQUIRED_ITEMS) == 27
    assert len(combined_items) == 24
    combined_ids = required_completion_item_ids(combined_area_keys_hub=True)
    assert ownership_complete(combined_ids, combined_area_keys_hub=True)
    assert not ownership_complete(combined_ids - {kirby_data.item_key_to_id["AREA_KEY_3"]}, combined_area_keys_hub=True)


@pytest.mark.parametrize(
    ("seed", "extra_options"),
    [
        (115310, {"random_starting_mirror": 0}),
        (115311, {"random_starting_mirror": 1}),
        (115312, {"goal": Goal.option_full_completion}),
        (115313, {"experimental_room_transition_randomization": 1}),
        (115314, {"accessibility": 2}),
    ],
    ids=["standard", "random_starting_mirror", "full_completion", "coupled_er", "minimal"],
)
def test_combine_area_keys_hub_full_generation(seed: int, extra_options: dict[str, Any]) -> None:
    """Full restrictive generation, validation, and playthrough succeed with combined Area Keys enabled."""
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=seed,
        options={
            "area_keys": 1,
            "combine_area_keys_and_hub_connections": 1,
            **extra_options,
        },
    )
    distribute_items_restrictive(mw)
    call_all(mw, "post_fill")
    all_state = mw.get_all_state(False)
    assert mw.has_beaten_game(all_state, 1)
    validate_all_checks(mw, [1])
    assert mw.can_beat_game()


def test_combine_area_keys_hub_universal_tracker_roundtrip() -> None:
    """Universal Tracker round-trips combine_area_keys_and_hub_connections and enforces slot binding."""
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=115320,
        options={"area_keys": 1, "combine_area_keys_and_hub_connections": 1},
    )
    distribute_items_restrictive(mw)
    call_all(mw, "post_fill")
    slot = json.loads(json.dumps(mw.worlds[1].fill_slot_data()))
    assert slot["combine_area_keys_and_hub_connections"] is True
    assert slot["tracker"]["options"]["combine_area_keys_and_hub_connections"] == 1

    rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
    rebuilt.generation_is_fake = True
    for step in gen_steps:
        call_all(rebuilt, step)
    assert cast(KirbyAmWorld, rebuilt.worlds[1]).options.combine_area_keys_and_hub_connections.value == 1

    orig_state = mw.get_all_state(False)
    ut_state = rebuilt.get_all_state(False)
    for loc in mw.get_locations(1):
        assert loc.can_reach(orig_state) == rebuilt.get_location(loc.name, 1).can_reach(ut_state)

    with pytest.raises(ValueError, match="combine_area_keys_and_hub_connections"):
        validate_tracker_option_binding(
            slot,
            {**slot["tracker"]["options"], "combine_area_keys_and_hub_connections": 0},
        )


@pytest.mark.asyncio
async def test_combine_area_keys_hub_rom_config_and_client_sync(tmp_path: Any) -> None:
    """ROM option bits, Hub ownership mask sync, progress restore, and delivery guard handle combined keys."""
    for area_keys_val, combine_val, rsm_val, expected in (
        (0, 1, 0, AREA_KEYS_CONFIG_OFF),
        (1, 0, 0, AREA_KEYS_CONFIG_ON | STARTING_RAINBOW_ROUTE_KEY_CONFIG_BIT),
        (1, 1, 0, AREA_KEYS_CONFIG_ON | STARTING_RAINBOW_ROUTE_KEY_CONFIG_BIT | COMBINED_AREA_KEY_HUB_CONFIG_BIT),
        (
            1,
            1,
            1,
            AREA_KEYS_CONFIG_ON
            | STARTING_RAINBOW_ROUTE_KEY_CONFIG_BIT
            | COMBINED_AREA_KEY_HUB_CONFIG_BIT
            | RANDOM_STARTING_MIRROR_CONFIG_BIT,
        ),
    ):
        mw = setup_multiworld(
            KirbyAmWorld,
            seed=115330 + area_keys_val * 4 + combine_val * 2 + rsm_val,
            options={
                "area_keys": area_keys_val,
                "combine_area_keys_and_hub_connections": combine_val,
                "random_starting_mirror": rsm_val,
            },
        )
        world = cast(KirbyAmWorld, mw.worlds[1])
        world.auth = b"0123456789ABCDEF"
        rom_patch = _DummyPatch()
        write_tokens(world, cast(Any, rom_patch))
        written = [
            int.from_bytes(token_data, "little")
            for _ttype, offset, token_data in rom_patch.token_writes
            if offset == AREA_KEYS_CONFIG_ROM_OFFSET
        ]
        assert written == [expected]

    client = KirbyAmClient()
    client_any = cast(Any, client)
    sock = object()
    ctx = SimpleNamespace(
        slot_data={"area_keys": True, "combine_area_keys_and_hub_connections": True},
        server=SimpleNamespace(socket=sock),
        auth="dGVzdGF1dGg=",
        team=0,
        slot=1,
        seed_name="seed-1153",
        bizhawk_ctx=SimpleNamespace(_send_message=AsyncMock()),
        items_received=[
            SimpleNamespace(item=kirby_data.item_key_to_id["AREA_KEY_3"], player=1, location=1),
            SimpleNamespace(item=kirby_data.item_key_to_id["AREA_KEY_7"], player=1, location=2),
            SimpleNamespace(item=kirby_data.item_key_to_id["HUB_CONNECTION_RAINBOW_ROUTE_EAST"], player=1, location=3),
        ],
    )
    client._connected_slot_rejected = False
    client_any._server_session_ready = Mock(return_value=True)
    session_key = client_any._authenticated_session_key(ctx)
    client._received_item_history = (sock, session_key, tuple(ctx.items_received))

    writes: list[tuple[int, bytes, str]] = []

    async def fake_write(_connector: Any, ops: list[tuple[int, bytes, str]]) -> None:
        writes.extend(ops)

    with patch.object(runtime, "write", side_effect=fake_write), patch.object(
        client, "_transport_addr", return_value=0x0203F100
    ):
        mask = await client._sync_hub_connection_item_ownership(cast(Any, ctx))

    expected_mask = (
        combined_hub_door_mask_for_area_id(3)
        | combined_hub_door_mask_for_area_id(7)
        | (1 << 1)
    )
    assert mask == expected_mask
    assert writes[-1] == (0x0203F100, expected_mask.to_bytes(4, "little"), "System Bus")

    # Verify progress bit restoration ORs combined hub door bits for acknowledged Area Keys 2..9.
    restore_writes: list[tuple[int, bytes, str]] = []

    async def fake_guarded_write(_connector: Any, ops: list[tuple[int, bytes, str]], _guards: Any) -> bool:
        restore_writes.extend(ops)
        return True

    from ..copy_room_protocol import COPY_ROOM_MARKER

    async def fake_read(_connector: Any, _reads: Any) -> list[bytes]:
        raw_ctx = bytearray(36)
        raw_ctx[0:4] = (1).to_bytes(4, "little")
        raw_ctx[8:12] = (0).to_bytes(4, "little")
        raw_ctx[28:32] = (0x4B41504D).to_bytes(4, "little")
        return [
            bytes(raw_ctx),
            (0xA8000000).to_bytes(4, "little"),
            bytes(4),
            b"\x11" * 16,
            COPY_ROOM_MARKER,
        ]

    client._health_rom_auth = b"\x11" * 16
    client._delivered_item_index = 1
    client_any._receipt_journal = SimpleNamespace(
        acknowledged=lambda key: key == receipt_key(ctx.items_received, 0),
    )
    ctx.bizhawk_ctx.streams = object()
    with patch.object(runtime, "read", side_effect=fake_read), patch.object(
        runtime, "guarded_write", side_effect=fake_guarded_write
    ), patch("worlds.kirbyam.client.decode_copy_room_snapshot", return_value=SimpleNamespace(slot=0)), patch.object(
        client, "_require_auth_token_offset", return_value=0x08001000
    ):
        restored = await client._restore_confirmed_file_progress(cast(Any, ctx), flag_addr=0x0203F004)

    assert not restored
    expected_restore_mask = (1 << (3 - 2)) | combined_hub_progress_mask_for_area_id(3)
    assert restore_writes[0][1][:4] == expected_restore_mask.to_bytes(4, "little")

    # Verify delivery offer guard requires the matching combined hub mask bits.
    client._progress_receipt_fence = []
    client_any._receipt_journal = SimpleNamespace(
        acknowledged=lambda _key: False,
        resolve=lambda *_args: None,
    )
    delivery_cfg = DeliveryConfig(
        area_key_item_id_to_area_id=_AREA_KEY_ITEM_ID_TO_AREA_ID,
        hub_connection_item_id_to_door_index=_HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX,
    )
    dctx = DeliveryContext(
        receipt_session=(session_key, client._health_rom_auth),
        delivery_socket=sock,
        delivery_streams=ctx.bizhawk_ctx.streams,
        flag_addr=0x0203F004,
        counter_addr=None,
        id_addr=0x0203F008,
        player_addr=0x0203F00C,
    )
    area7_id = kirby_data.item_key_to_id["AREA_KEY_7"]
    offer = [
        (dctx.id_addr, area7_id.to_bytes(4, "little"), "System Bus"),
        (dctx.flag_addr, (1).to_bytes(4, "little"), "System Bus"),
    ]
    partial_mask = 1 << COMBINED_HUB_DOORS_BY_AREA_ID[7][0]
    with patch.object(client, "_transport_addr", return_value=0x0203F100), patch.object(
        client, "_sync_hub_connection_item_ownership", AsyncMock(return_value=partial_mask)
    ), patch("worlds.kirbyam.client_delivery._read_progress_fence_guards", AsyncMock(return_value=(True, []))):
        sent, _ = await _dispatch_offer_write(
            client,
            ctx,
            dctx,
            area7_id,
            ctx.items_received[1],
            offer,
            pending_receipt="r0",
            teleport_guards=None,
            teleport_request=None,
            config=delivery_cfg,
        )
    assert not sent

    full_area7_mask = combined_hub_door_mask_for_area_id(7)
    with patch.object(client, "_transport_addr", return_value=0x0203F100), patch.object(
        client, "_sync_hub_connection_item_ownership", AsyncMock(return_value=full_area7_mask)
    ), patch("worlds.kirbyam.client_delivery._read_progress_fence_guards", AsyncMock(return_value=(True, []))), patch(
        "worlds.kirbyam.client_delivery.runtime.guarded_write", AsyncMock(return_value=True)
    ) as gw_mock:
        sent_ok, _ = await _dispatch_offer_write(
            client,
            ctx,
            dctx,
            area7_id,
            ctx.items_received[1],
            offer,
            pending_receipt="r1",
            teleport_guards=None,
            teleport_request=None,
            config=delivery_cfg,
        )
    assert sent_ok
    assert (0x0203F100, full_area7_mask.to_bytes(4, "little"), "System Bus") in gw_mock.call_args.args[2]
