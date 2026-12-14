"""Full completion cannot confuse physical actions, ownership, or save identity."""
from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from NetUtils import ClientStatus
from ..client import KirbyAmClient
from ..completion import (
    CompletionProgress, FULL_COMPLETION_MARKER, FULL_COMPLETION_MARKER_OFFSET, PHYSICAL_IDS,
    PHYSICAL_CHECK_SAVE_VERSION, PHYSICAL_SAVE_MASK,
    PHYSICAL_SAVE_TAG, REQUIRED_ITEM_IDS, ROOM_INDICES, merge_acknowledged_levers,
    native_progress, ownership_complete, physical_check_save_marker, saved_physical_mask,
)
from ..vitality import VITALITY_ITEM_IDS
from .test_client import _run_goal_command
from .conftest import admit_test_slot
from . import test_post_clear_gameplay

completed_save = test_post_clear_gameplay.completed_save

AUTH = bytes(range(16))


def complete_native(save_id: int = 0) -> list[bytes]:
    visits = bytearray(576)
    for index in ROOM_INDICES:
        visits[index * 2:index * 2 + 2] = b'\x00\x80'
    return [(2**84 - 1).to_bytes(16, 'little'), (255).to_bytes(4, 'little'), bytes(visits),
            (1).to_bytes(4, 'little') * 15, save_id.to_bytes(2, 'little'),
            (9999).to_bytes(4, 'little'), bytes(4)]


def progress(values: list[bytes]) -> CompletionProgress:
    result = native_progress(values)
    assert result is not None
    return result


def record(mask: int = PHYSICAL_SAVE_MASK) -> bytes:
    return AUTH + (PHYSICAL_SAVE_TAG | mask).to_bytes(4, 'little')


@pytest.mark.parametrize('family,index', [('chest', i) for i in range(84)]
                         + [('room', i) for i in ROOM_INDICES]
                         + [('switch', i) for i in range(15)] + [('shard', i) for i in range(8)])
def test_every_native_obligation_is_required(family: str, index: int) -> None:
    values = complete_native()
    assert progress(values).complete
    if family == 'room':
        visits = bytearray(values[2])
        visits[index * 2:index * 2 + 2] = bytes(2)
        values[2] = bytes(visits)
    elif family == 'switch':
        switches = bytearray(values[3])
        switches[index * 4:index * 4 + 4] = bytes(4)
        values[3] = bytes(switches)
    else:
        field = 0 if family == 'chest' else 1
        # Spare bits cannot compensate for the missing real requirement.
        bits = int.from_bytes(values[field], 'little') & ~(1 << index)
        bits |= 1 << (100 if field == 0 else 16)
        values[field] = bits.to_bytes(len(values[field]), 'little')
    assert not progress(values).complete


@pytest.mark.parametrize('state', [0, 100, 200, 300, 9998, 10001, 65535])
def test_clear_is_required_and_unknown_states_cannot_complete(state: int) -> None:
    values = complete_native()
    values[5] = state.to_bytes(4, 'little')
    result = native_progress(values)
    assert result is None or not result.complete


@pytest.mark.parametrize('index', range(7))
def test_short_reads_fail_closed(index: int) -> None:
    values = complete_native()
    values[index] = values[index][:-1]
    assert native_progress(values) is None


def test_invalid_save_demo_and_stale_percentage_are_not_evidence() -> None:
    values = complete_native(3)
    assert native_progress(values) is None
    values = complete_native()
    values[6] = (16).to_bytes(4, 'little')
    assert native_progress(values) is None
    # No percentage input: neither a cached100 nor a latched10000 fills a missing chest.
    values = complete_native()
    values[5] = (10000).to_bytes(4, 'little')
    values[0] = bytes(16)
    assert not progress(values).complete


def test_full_completion_ownership_ignores_every_vitality_counter() -> None:
    required = set(REQUIRED_ITEM_IDS)
    assert ownership_complete(required)
    assert ownership_complete([*required, *VITALITY_ITEM_IDS])
    for item in required:
        assert not ownership_complete((required - {item}) | set(VITALITY_ITEM_IDS))
    assert progress(complete_native()).complete


def test_saved_mask_and_legacy_migration_do_not_invent_physical_pulls() -> None:
    assert saved_physical_mask(record(), AUTH) == PHYSICAL_SAVE_MASK
    assert saved_physical_mask(record(), bytes(16)) is None
    legacy = AUTH + (0x48530000 | 0x4321).to_bytes(4, 'little')
    migrated = merge_acknowledged_levers(legacy, AUTH, 2)
    assert saved_physical_mask(migrated, AUTH) == 0x4321 | (2 << 15)
    assert merge_acknowledged_levers(migrated, AUTH, 2) == migrated
    assert saved_physical_mask(merge_acknowledged_levers(record(), bytes(16), 1), bytes(16)) == 1 << 15


def test_cosmetic_boss_bits_survive_ack_recovery_without_proving_checks() -> None:
    v3_tag = 0x50000000
    only_cosmetics = 0xA5 << 19
    with_cosmetics = AUTH + (v3_tag | only_cosmetics).to_bytes(4, "little")
    assert saved_physical_mask(with_cosmetics, AUTH) == 0
    healed = merge_acknowledged_levers(with_cosmetics, AUTH, 0b1001)
    assert healed == AUTH + (v3_tag | only_cosmetics | (0b1001 << 15)).to_bytes(4, "little")
    assert saved_physical_mask(healed, AUTH) == 0b1001 << 15
    assert merge_acknowledged_levers(healed, AUTH, 0b1000) == healed
    assert saved_physical_mask(healed, bytes(16)) is None
    fresh = merge_acknowledged_levers(healed, bytes(16), 2)
    assert fresh == bytes(16) + (0x48400000 | (2 << 15)).to_bytes(4, "little")


def setup_client(ctx: Any, physical_version: int = PHYSICAL_CHECK_SAVE_VERSION) -> Any:
    client: Any = KirbyAmClient()
    client.initialize_client()
    ctx.slot_data = {'goal': 5, 'full_completion_version': 1, 'physical_check_save_version': physical_version}
    ctx.auth = base64.b64encode(AUTH).decode()
    ctx.checked_locations = set(PHYSICAL_IDS)
    ctx.server_locations = set(PHYSICAL_IDS)
    ctx.finished_game = False
    ctx.items_received = [SimpleNamespace(item=item, location=100, player=1) for item in REQUIRED_ITEM_IDS]
    client._health_rom_auth = AUTH
    admit_test_slot(ctx)  # type: ignore[no-untyped-call]
    client._mark_received_item_history_ready(ctx, ctx.server.socket)
    client._lever_checked_session = client._authenticated_session_key(ctx)
    client._post_clear_player_task_active = AsyncMock(return_value=True)
    return client


@pytest.mark.asyncio
@pytest.mark.parametrize('save_id', [0, 1, 2])
async def test_goal_complete_after_ack_dedup_and_reconnect(mock_bizhawk_context: Any, save_id: int) -> None:
    ctx = mock_bizhawk_context
    client = setup_client(ctx)
    values = complete_native(save_id) + [record(), bytes([6])]
    with patch('worlds.kirbyam.client.bizhawk.guarded_read', new_callable=AsyncMock) as read, \
            patch.object(client, '_display_client_message', new_callable=AsyncMock):
        read.side_effect = [values, [], values]
        await client._maybe_report_goal(ctx)
        await client._maybe_report_goal(ctx)
        ctx.send_msgs.assert_awaited_once_with([{'cmd': 'StatusUpdate', 'status': ClientStatus.CLIENT_GOAL}])
        assert read.call_args_list[0].args[2][1] == (FULL_COMPLETION_MARKER_OFFSET, FULL_COMPLETION_MARKER, 'ROM')
        # New connection can finish without replaying the final boss.
        ctx.send_msgs.reset_mock()
        client = setup_client(ctx)
        read.side_effect = [values, []]
        await client._maybe_report_goal(ctx)
        ctx.send_msgs.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', sorted(PHYSICAL_IDS))
async def test_every_physical_ack_required(mock_bizhawk_context: Any, missing: int) -> None:
    ctx = mock_bizhawk_context
    client = setup_client(ctx)
    ctx.checked_locations.remove(missing)
    client._native_goal_signal_seen = True
    with patch('worlds.kirbyam.client.bizhawk.guarded_read', new_callable=AsyncMock) as read:
        await client._maybe_report_goal(ctx, ai_state_override=10000)
        read.assert_not_awaited()
    ctx.send_msgs.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['no_version', 'bool_version', 'history', 'foreign_auth', 'missing_item',
                                  'inactive_check', 'marker', 'short', 'foreign_save', 'physical',
                                  'rewind', 'menu', 'credits'])
async def test_completion_fail_closed(mock_bizhawk_context: Any, case: str) -> None:
    ctx = mock_bizhawk_context
    client = setup_client(ctx)
    values = complete_native() + [record(), bytes([6])]
    if case == 'no_version':
        del ctx.slot_data['full_completion_version']
    if case == 'bool_version':
        ctx.slot_data['full_completion_version'] = True
    if case == 'history':
        client._received_item_history = None
    if case == 'foreign_auth':
        ctx.auth = 'different'
    if case == 'missing_item':
        ctx.items_received.pop()
    if case == 'inactive_check':
        ctx.server_locations.remove(next(iter(PHYSICAL_IDS)))
    if case == 'menu':
        client._post_clear_player_task_active.return_value = False
    if case == 'credits':
        values[6] = (0x20).to_bytes(4, 'little')
    if case == 'short':
        values[0] = b''
    if case == 'foreign_save':
        values[7] = bytes(20)
    if case == 'physical':
        values[7] = record(PHYSICAL_SAVE_MASK & ~(1 << 15))
    with patch('worlds.kirbyam.client.bizhawk.guarded_read', new_callable=AsyncMock) as read:
        read.side_effect = [None if case == 'marker' else values, None if case == 'rewind' else []]
        await client._maybe_report_goal(ctx)
    ctx.send_msgs.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['socket', 'slot', 'seed', 'connector', 'slot_data', 'history'])
async def test_session_change_during_read_cannot_finish(mock_bizhawk_context: Any, change: str) -> None:
    ctx = mock_bizhawk_context
    client = setup_client(ctx)

    async def read(*args: Any) -> list[bytes]:
        if change == 'socket':
            ctx.server.socket = SimpleNamespace(closed=False)
        elif change == 'connector':
            ctx.bizhawk_ctx = object()
        elif change == 'slot_data':
            ctx.slot_data = dict(ctx.slot_data)
        elif change == 'history':
            ctx.items_received = []
        elif change == 'seed':
            ctx.server_seed_name = 'new'
        else:
            ctx.slot = 2
        return complete_native() + [record(), bytes([6])]
    with patch('worlds.kirbyam.client.bizhawk.guarded_read', side_effect=read):
        await client._maybe_report_goal(ctx)
    ctx.send_msgs.assert_not_awaited()


def test_goal_description() -> None:
    result = _run_goal_command({'goal': 5, 'full_completion_version': 1})
    assert '272 native rooms' in result[0]
    assert 'Vitality ownership and Goal Games are not required' in result[0]


@pytest.mark.asyncio
@pytest.mark.parametrize('race', [None, 'owner', 'task', 'credits'])
async def test_real_player_evidence_reaches_final_guard(
    completed_save: Any, mock_bizhawk_context: Any, race: str | None,
) -> None:
    from ..completion import NATIVE_READS, PHYSICAL_SAVE_ADDRESS
    _unused, _ctx, memory, hp, owner, task, _header = completed_save
    ctx = mock_bizhawk_context
    client = setup_client(ctx)
    del client._post_clear_player_task_active  # Exercise shipping helper, not the ordinary mock.
    for (address, _size, _domain), value in zip(NATIVE_READS, complete_native()):
        memory[address] = value
    memory[hp] = bytes([6])
    memory[PHYSICAL_SAVE_ADDRESS] = record()
    memory[0xF00000] = AUTH
    memory[FULL_COMPLETION_MARKER_OFFSET] = FULL_COMPLETION_MARKER
    memory[0x0203B040] = (0x4B41504D).to_bytes(4, 'little')
    final_guards = []

    async def guarded(_ctx: Any, reads: Any, guards: Any) -> list[bytes] | None:
        if not reads:
            final_guards.extend(guards)
            if race == 'owner':
                memory[owner] = bytes(4)
            elif race == 'task':
                memory[task] = bytes(20)
            elif race == 'credits':
                memory[0x0203AD10] = (0x20).to_bytes(4, 'little')
        if any(bytes(memory.get(address, b'')) != expected for address, expected, _domain in guards):
            return None
        return [bytes(memory[address]) for address, _size, _domain in reads]

    with patch('worlds.kirbyam.client.bizhawk.guarded_read', side_effect=guarded), \
            patch.object(client, '_display_client_message', new_callable=AsyncMock):
        await client._maybe_report_goal(ctx)
    assert {owner, task, 0x03003A58} <= {address for address, _value, _domain in final_guards}
    assert ctx.send_msgs.await_count == (1 if race is None else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize('race', [None, 'socket', 'slot', 'invalid_file', 'guard'])
async def test_acknowledged_lever_restore_uses_guarded_native_record(
    mock_bizhawk_context: Any, race: str | None,
) -> None:
    from ..completion import PHYSICAL_SAVE_ADDRESS, SAVE_ID_ADDRESS
    ctx = mock_bizhawk_context
    client = setup_client(ctx)
    previous = record(0x1234)
    save = (2 if race != 'invalid_file' else 3).to_bytes(2, 'little')

    async def read(*_args: Any) -> list[bytes] | None:
        if race == 'socket':
            ctx.server.socket = SimpleNamespace(closed=False)
        elif race == 'slot':
            ctx.slot = 2
        return None if race == 'guard' else [previous, save]

    with patch('worlds.kirbyam.client.bizhawk.guarded_read', side_effect=read), \
            patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as write:
        await client._reconcile_lever_activations(ctx)
    if race is not None:
        write.assert_not_awaited()
    else:
        writes, guards = write.call_args.args[1:]
        assert writes == [(PHYSICAL_SAVE_ADDRESS, record(0x1234 | (15 << 15)), 'System Bus')]
        assert (SAVE_ID_ADDRESS, save, 'System Bus') in guards
        assert (PHYSICAL_SAVE_ADDRESS, previous, 'System Bus') in guards
        assert (0xF00000, AUTH, 'ROM') in guards
        assert (FULL_COMPLETION_MARKER_OFFSET, FULL_COMPLETION_MARKER, 'ROM') in guards


@pytest.mark.asyncio
@pytest.mark.parametrize('version,rom_version,allowed', [
    (1, 1, False), (2, 2, True), (1, 2, False), (2, 1, False), (True, 1, False),
    (3, 2, False), (None, 2, False),
])
async def test_physical_save_protocol_matches_before_watcher_writes(
    mock_bizhawk_context: Any, version: Any, rom_version: int, allowed: bool,
) -> None:
    from .test_vitality_protocol import _identity

    ctx = mock_bizhawk_context
    client = setup_client(ctx, version)
    memory = _identity(client, ctx)
    ctx.slot_data["physical_check_save_version"] = version
    ctx.items_received = []  # Test the physical boundary without unrelated Hub setup.
    memory[FULL_COMPLETION_MARKER_OFFSET, 'ROM'] = (FULL_COMPLETION_MARKER if rom_version == 2 else b"APFULL01")

    async def read(_ctx: Any, requests: Any) -> list[bytes]:
        return [memory[address, domain] for address, _size, domain in requests]

    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read), \
         patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock) as death, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as write, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as guarded:
        assert await client._health_protocol_ready(ctx) == allowed
        if not allowed:
            await client.game_watcher(ctx)
            death.assert_not_awaited()
            write.assert_not_awaited()
            guarded.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('old_session,swap_before_write', [
    (False, False), (True, False), (True, True), (False, True),
])
async def test_same_auth_rom_swap_cannot_overwrite_shared_physical_save(
    mock_bizhawk_context: Any, old_session: bool, swap_before_write: bool,
) -> None:
    from ..completion import PHYSICAL_SAVE_ADDRESS, SAVE_ID_ADDRESS

    # A version-1 slot is rejected outright. A current slot cannot complete
    # an in-flight write to an old ROM with the same token and save bytes.
    ctx = mock_bizhawk_context
    client = setup_client(ctx, 1 if old_session else PHYSICAL_CHECK_SAVE_VERSION)
    initial_marker = b"APFULL01" if old_session and swap_before_write else FULL_COMPLETION_MARKER
    next_marker = (FULL_COMPLETION_MARKER if old_session else b"APFULL01") if swap_before_write else None
    previous = AUTH + (0x50000000 | (1 << 19) | 0x1234).to_bytes(4, 'little')
    memory = {
        (PHYSICAL_SAVE_ADDRESS, "System Bus"): previous,
        (SAVE_ID_ADDRESS, "System Bus"): bytes(2),
        (0xF00000, "ROM"): AUTH,
        (0x0203B040, "System Bus"): (0x4B41504D).to_bytes(4, 'little'),
        (FULL_COMPLETION_MARKER_OFFSET, "ROM"): initial_marker,
    }
    assert physical_check_save_marker(1) is None
    assert physical_check_save_marker(PHYSICAL_CHECK_SAVE_VERSION) == b"APFULL02"
    marker_key = (FULL_COMPLETION_MARKER_OFFSET, "ROM")

    def matched(guards: Any) -> bool:
        return all(memory[address, domain] == expected for address, expected, domain in guards)

    async def read(_ctx: Any, requests: Any, guards: Any) -> list[bytes] | None:
        if not matched(guards):
            return None
        values = [memory[address, domain] for address, _size, domain in requests]
        if next_marker is not None:
            memory[marker_key] = next_marker
        return values

    async def write(_ctx: Any, updates: Any, guards: Any) -> bool:
        if not matched(guards):
            return False
        for addr, value, domain in updates:
            memory[addr, domain] = value
        return True

    with patch('worlds.kirbyam.client.bizhawk.guarded_read', side_effect=read), \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', side_effect=write) as write_call:
        await client._reconcile_lever_activations(ctx)
    assert write_call.await_count == (0 if old_session else 1)
    post = previous if old_session or swap_before_write else merge_acknowledged_levers(previous, AUTH, 15)
    assert memory[PHYSICAL_SAVE_ADDRESS, "System Bus"] == post
    assert saved_physical_mask(post, AUTH) == (0x1234 if post == previous else 0x79234)


def test_packaged_full_completion_and_goal_markers_do_not_overlap() -> None:
    """Inspect the appended extension, whose bytes do not depend on the clean ROM."""
    from pathlib import Path
    import bsdiff4  # type: ignore[import-untyped]
    from ..goal_game_protocol import GOAL_MARKER, GOAL_MARKER_OFFSET

    patch_bytes = (Path(__file__).parents[1] / 'data/base_patch_us.bsdiff4').read_bytes()
    image = bsdiff4.patch(bytes(0x1000000), patch_bytes)
    assert GOAL_MARKER_OFFSET == 0x1000010
    assert FULL_COMPLETION_MARKER_OFFSET == 0x1000018
    assert GOAL_MARKER_OFFSET + len(GOAL_MARKER) <= FULL_COMPLETION_MARKER_OFFSET
    assert image[GOAL_MARKER_OFFSET:GOAL_MARKER_OFFSET + 8] == GOAL_MARKER
    assert image[FULL_COMPLETION_MARKER_OFFSET:FULL_COMPLETION_MARKER_OFFSET + 8] == FULL_COMPLETION_MARKER


def _make_full_completion_cmd_ctx(active: set[int], checked: set[int]):
    from worlds._bizhawk.context import AuthStatus
    from ..options import Goal
    from ..runtime_session import ConnectedSlot

    ctx = SimpleNamespace(
        game=KirbyAmClient.game,
        slot_data={"goal": Goal.option_full_completion},
        server=SimpleNamespace(socket=SimpleNamespace(open=True, closed=False)),
        checked_locations=checked,
        missing_locations=active - checked,
        server_locations=active,
        auth=base64.b64encode(AUTH).decode(),
        team=0,
        slot=1,
        finished_game=False,
        send_msgs=AsyncMock(),
        items_received=[],
        server_seed_name="current-seed",
        connected_identity=("current-seed", 0, 1),
        auth_status=AuthStatus.AUTHENTICATED,
        bizhawk_ctx=object(),
    )
    ctx._kirby_connected_slot = ConnectedSlot.from_context(ctx)
    return ctx


def _run_goal_cmd(ctx, command: str = "/goal", expected: bool = True) -> list[str]:
    from worlds._bizhawk.context import BizHawkClientCommandProcessor
    from ..client import _build_kirbyam_command_processor

    processor = _build_kirbyam_command_processor(BizHawkClientCommandProcessor)(ctx)
    with patch.object(processor, "output") as output:
        assert processor(command) is expected
    ctx.send_msgs.assert_not_awaited()
    return [call.args[0] for call in output.call_args_list]


@pytest.mark.parametrize("remaining", [99, 11, 10, 1, 0])
def test_full_completion_progress(remaining: int) -> None:
    from ..completion import PHYSICAL_CHECK_NAMES
    from ..data import data

    missing = set(sorted(PHYSICAL_IDS, reverse=True)[:remaining])
    # Acknowledged optional checks and pending local checks must not affect the tally.
    other = next(
        loc.location_id for loc in data.locations.values()
        if loc.location_id is not None and loc.location_id not in PHYSICAL_IDS
    )
    ctx = _make_full_completion_cmd_ctx(set(PHYSICAL_IDS) | {other}, (set(PHYSICAL_IDS) - missing) | {other})
    ctx.locations_checked = missing.copy()
    names = sorted((PHYSICAL_CHECK_NAMES[location] for location in missing), key=str.casefold)
    expected = f"{len(PHYSICAL_IDS) - remaining}/{len(PHYSICAL_IDS)} checks done."
    if remaining > 10:
        expected += f" Have you checked {names[0]}?"
    elif remaining:
        expected += " Here's what's left: " + ", ".join(names)
    assert _run_goal_cmd(ctx) == [expected]
    assert not ctx.finished_game


def test_full_completion_does_not_use_stale_checks_after_disconnect() -> None:
    from worlds._bizhawk.context import AuthStatus

    target = min(PHYSICAL_IDS)
    ctx = _make_full_completion_cmd_ctx(set(PHYSICAL_IDS), {target})
    assert _run_goal_cmd(ctx)[0].startswith("1/99 checks done.")
    ctx.server.socket.closed = True
    assert "checks done" not in _run_goal_cmd(ctx)[0]
    ctx.server = SimpleNamespace(socket=SimpleNamespace(open=True, closed=False))
    ctx.auth_status = AuthStatus.PENDING
    assert "checks done" not in _run_goal_cmd(ctx)[0]
    reconnected = _make_full_completion_cmd_ctx(set(PHYSICAL_IDS), set())
    assert _run_goal_cmd(reconnected)[0].startswith("0/99 checks done.")
    reconnected.missing_locations.remove(target)  # incomplete server snapshot
    assert "checks done" not in _run_goal_cmd(reconnected)[0]
