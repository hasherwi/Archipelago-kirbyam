"""Reverse only the pinned Mirra additions in frozen historical contracts."""
from copy import deepcopy
from .kibble310_history import digest
from .frosty825_history import before_frosty825_generated
from .cabbage_statue_history import before_cabbage_statues_target

EAST_TARGET = 'mirra_141_east_moonlight'
EAST_OWNER = 'REGION_RAINBOW_ROUTE/ROOM_1_41__LOGIC__EAST_MOONLIGHT'
TARGET = 'mirra_141_top_mustard'
OWNER = 'REGION_RAINBOW_ROUTE/ROOM_1_41__LOGIC__TOP_MUSTARD'


def before_mirra141_targets(rows):
    result = []
    for row in rows:
        row = {**row, 'target': before_frosty825_generated(before_cabbage_statues_target(row['target']))}
        if row['target']['id'] == 'normal_815_vitality':
            assert row['owner'] == 'REGION_OLIVE_OCEAN/ROOM_6_CHEST_1'
            assert digest({k: v for k, v in row['target'].items() if k != 'region'}) == 'f90ff17ad62d31b79812b6281f725386cd2c6665766a9c0b7c6319f6404335d0'
        elif row['target']['id'] == 'normal_534_room15_entry':
            assert row['owner'] == 'REGION_RAINBOW_ROUTE/ROOM_1_34'
            assert digest({k: v for k, v in row['target'].items() if k != 'region'}) == 'c278b3911a413023b1862cf1ee7ecdf3b9bdcd8880b47e7e2f99847793e91eb9'
        elif row['target']['id'] == 'normal_534_mustard_entry':
            assert row['owner'] == 'REGION_RAINBOW_ROUTE/ROOM_1_34'
            assert row['target'].get('region', row['owner']) == row['owner']
            assert digest({k: v for k, v in row['target'].items() if k != 'region'}) == 'fc15b9ec9af07ecec1d1c938926749300f56e62ffa583f99aa7259486a78458c'
        elif row['target']['id'] == 'mirra_811_olive':
            assert row['owner'] == 'REGION_OLIVE_OCEAN/ROOM_6_10'
            assert row['target'].get('region', row['owner']) == row['owner']
            assert digest({k: v for k, v in row['target'].items() if k != 'region'}) == '6b909bdbf7974e628b643dbad8cd139462bb0eab92429503feb01657fb5c31bc'
        elif row['target']['id'] == 'mirra_117_carrot':
            assert row['owner'] == 'REGION_RAINBOW_ROUTE/ROOM_1_24'
            assert row['target'].get('region', row['owner']) == row['owner']
            assert digest({k: v for k, v in row['target'].items() if k != 'region'}) == '0baa3f5839ea311b821629ee68d32b9b0570045d1e90012b2b58e9b511380f1d'
        elif row['target']['id'] == EAST_TARGET:
            assert row['owner'] == EAST_OWNER
            assert digest(row['target']) == '020e2c9b461897ee37349d474a340458b0fa47d781d955b1a7f1fd396146d48f'
        elif row['target']['id'] == TARGET:
            assert row['owner'] == OWNER
            assert digest(row['target']) == '2e7f9f36c385cddcfe449fa2f197e39a7f6a663e9c37756884a59cd305e7ebd9'
        else:
            result.append(row)
    return result


def before_mirra141_surfaces(rows):
    result = deepcopy(rows)
    for row in result:
        if (row['owner'], row['kind'], row['target']) == ('REGION_OLIVE_OCEAN/ROOM_6_CHEST_1', 'location', 'VITALITY_CHEST_OLIVE_OCEAN'):
            assert row['requirement'] is None
            row['requirement'] = 'can_break_block'
        if (row['owner'], row['kind'], row['target']) == ('REGION_RAINBOW_ROUTE/ROOM_1_34', 'exit', 'REGION_MUSTARD_MOUNTAIN/ROOM_4_15'):
            assert row['requirement'] is None
            row['requirement'] = 'can_break_block'
        if (row['owner'], row['kind'], row['target']) == ('REGION_RAINBOW_ROUTE/ROOM_1_34', 'exit', 'REGION_MUSTARD_MOUNTAIN/ROOM_4_CHEST'):
            assert row['requirement'] is None
            row['requirement'] = 'can_break_block'
        if (row['owner'], row['kind'], row['target']) == ('REGION_OLIVE_OCEAN/ROOM_6_10', 'exit', 'REGION_OLIVE_OCEAN/ROOM_6_15'):
            assert row['requirement'] == 'can_swim'
            row['requirement'] = {'all': ['can_swim', 'can_break_block', 'can_mirra']}
        if (row['owner'], row['kind'], row['target']) == ('REGION_RAINBOW_ROUTE/ROOM_1_24', 'exit', 'REGION_CARROT_CASTLE/ROOM_5_02'):
            assert row['requirement'] is None
            row['requirement'] = {'all': ['can_break_block', 'can_mirra']}
        if (row['owner'], row['kind'], row['target']) == (EAST_OWNER, 'exit', 'REGION_MOONLIGHT_MANSION/ROOM_2_16'):
            assert row['requirement'] is None
            row['requirement'] = 'can_mirra'
        if (row['owner'], row['kind'], row['target']) == (OWNER, 'exit', 'REGION_MUSTARD_MOUNTAIN/ROOM_4_07'):
            assert row['requirement'] is None
            row['requirement'] = 'can_mirra'
    return result
