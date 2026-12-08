"""Project the exact later carrier witnesses out of frozen historical evidence."""
from copy import deepcopy

from .kibble310_history import digest
from .historical_graphs import historical_main_raw, without_direct_wheel_edge
from .conditional_route_history import before_conditional_routes_target
from .gsheet_playtest_history import before_gsheet_playtest_target

_PEP = {
    "metal_228_chest": "949e5e576c58aae85b6b2fd279c0f6b863a8d0b45ea9478cb8063259b418e19f",
    "metal_229_left1up": "b5a52ef7ee74e0decb0180313444993d483aeabb92f79e4c9d2d7a5a5b42cc19",
}
_MOON = {
    "bomb_708_right_c_main": "8ac0d56cad6bdfc902af1988811d4e9c99a6c8011c443a98ccfb8c4be68a14d3",
    "bomb_708_right_c_dead_end": "e2e3a0eb28180c32ef32585964937e262371bd95c97826098964f109d30217ca",
}

_NEW_ROUTES = {
    ('metal_537_beginning_notes', 'stock_bombar_short_missile'): (
        '9627113ad2df3a7c0671ab25433dbcd9c9575d387bcf5589aa6b6e7df8385b65'
    ),
    ('bomb_708_right_c_dead_end', 'normal_from_right_top'): (
        'e0e48258a721babc54ab9497c574e5c5f5ebd1e8a5554de055878d52182e8430'
    ),
    ('metal_708_forward', 'short_golem_missile'): '4ce7fe4bae6ada9fca6370d6124dc5b09d1c98768e69e5c9952f8f57979e8f9d',
    ('metal_708_743_main', 'short_golem_missile'): '0ec266d3a5e7ef277b6260eaceba5d634edf42d9e5d0e6ca815a77c5c9d9e6f0',
    ('metal_708_743_dead_end', 'short_golem_missile'): (
        '5066f0c7b02813badffe004ea869864f6078e928db32171b2a6bb5ee9ef72efd'
    ),
    ('metal_707_to_712', 'local_doo_missile'): 'cc02410eb78e4ca9503396505b87b5b02339db8eba7e9d1ae437b4fbe0b06733',
    ('peg_513_4_7', 'short_rocky_stone'): 'd6b8e49ac5872eff0b0a6e926bfb76b0f7065055c8747914b2b23133494b642f',
    ('peg_513_4_7', 'local_foley_stone'): '21e3beff6022cffbcdc3dca995d6eeb60b894a4d584b977c90c1272b6c6bc9fa',
    ('peg_527_56_16', 'local_giant_rocky_stone'): '2d8edbd3358818d7276a1f1756157a4ca709519a4246aa3987429f39622197bb',
    ('peg_527_56_16', 'short_bonkers_hammer'): 'ea03e381e5b690a9e31a0db4124cc2c372798c3cd69d0b88033b9584b66d7e66',
    ('peg_527_18_13', 'local_giant_rocky_stone'): '65d463316d44dd532255a75561d3efd75eb293c564bd1271311c71ac2ec6f250',
    ('peg_527_18_13', 'short_bonkers_hammer'): '5dccf00e44202bc11db6ae9a8422a372112fbf2bca41c6a68e46a20a64059fbf',
    ('peg_401_28_30', 'hub_490_east_smash'): '461ce97afa3c4a16192653831c17f4363a9009dba2e7c3e4c93283850ed88ee5',
    ('peg_411_4_3', 'hub_490_east_smash'): 'c53df49484a4cd9431499b4e8fc0f403104401d0de3e7cb8150e2431f02770be',
    ('peg_411_4_3', 'short_401_rocky'): 'b874e05a48f4cb97b517e8e12a116f6de7a0bed5bd3fc220f75a8942836bd08a',
    ('peg_510_7_7', 'short_bonkers_hammer'): 'be70fa057dff0925e51e7c3d7dfde30a8a26755c63b32614eab1b2e6595cc7db',
    ('rope_217_6_5', 'short_225_sword_knight'): '8c23a9ccd2ea61a911c952fe6d43c0a2bbbdc9413fa9177a7c76e8d5ca31c999',
    ('rope_228_11_21', 'short_sword_knight'): 'cb744a97a42b72bcc522b6645f529c680c3228829c3421bef970d704d339322d',
    ('rope_316_35_5', 'short_308_cupie'): 'f81d7f121366d0e8ab956179fa9e8972330e4083f0c4005fec44d1bbd630b455',
}
# Strictly pin all later admitted graphs before restoring the prior review baseline.
_LATER_GRAPHS = {
    'metal_141_left_forward': {
        'west_statue_smash': 'a94eab331dbd90f260c353bbed0f5fb707daa54d1a69de3b7310f49a5ebecdba',
    },
    'metal_141_right_forward': {
        'west_statue_smash': 'ff1e8915bf590603f0a055710c4834bc9dc1accd6dcf6c900e82515ad0816da6',
    },
    'metal_176_goal2_drink': {
        'local_fixed_hammer': '4ae1eb5a9410d5b95567fad7dcf93420d72c8c46d4056914e2b95fe7bdbd6af0',
        'short_giant_rocky_throw': '9304411bc7fed6da80035c894f9730a174eff63e7f99f2d6bc5fc2c8cb61cdce',
    },
    'metal_205_to_209_top': {
        'short_fixed_bonkers_ufo': '6b4bd5ee738bff7dcf0b5444548a1c874411554cfb53c6ec0eb5e5a59d887e10',
    },
    'metal_216_chest': {
        'peppermint291_east_fixed_ufo': 'a611e7bb4506e0c827ddd02dca4c0165bf76ba1a00769cbe47438283fbd5f02f',
        'peppermint291_local_fixed_smash': '97522cc7e3ee6a81169bd46eab6d8dc7035984c89cdb1e238bcac0fb4c2a2b3c',
        'peppermint291_short_fixed_foley_hammer': '9775393ff6aacff932c2efb636692192d5216bce3fbd39836da3a0392668ae98',
    },
    'metal_537_beginning_notes': {
        'local_fixed_cookin_smash': 'faa34a82b94a9dd1f9d1a7aed34f8f9f05dcbda32bf148b9736ed21d3391b36a',
        'local_fixed_sparky_stone': 'f0c023e24b5a864ab765ab00b7052d9eb6966f13bf47c8848bea1b678b8e3e8f',
        'local_fixed_sparky_ufo': '3c59014a4762b4d9464f337842afbccd14ebc126c9c1ddba74791295d48c58de',
    },
    'metal_557_goal1_tomato': {
        'short_first_flamer_burning': '37e54b0bcdb6cf16c6895310a2b941cbc8a5fea696408ff0b29a27ddcc8fad47',
        'short_first_rocky_hammer': '184a9b037cbfc01a97d94daaa81c1226d582fce05569cd853440ce13de6d2fcb',
        'short_sparky_burning': '0ed89294af23ce6e47ee8577b9bce8589f9ba3655c1bd8050beafd9c45d6b2f8',
    },
    'metal_707_to_712': {
        'east_statue_hammer': 'f38d8413afb70fe19207f433fec5d0a13335631f33d67cd388f893f4fc33c59c',
        'short_upper_batty_smash': '4c939ae9d5fb0e20c632a51967963ca69daf7105b01c6ed7bd7f3122e830c6e2',
    },
    'metal_708_743_dead_end': {
        'east_statue_hammer': 'dbb2134c725a15ac0ceb18e8a7b20c81e2059ec04e9d3ab6704c8a90b2ae70e7',
    },
    'metal_708_743_main': {
        'short_frosty_missile': 'f592aff2d792f34f88c9b4bf71f8e4ac88e35664c69c3004a40e706eac82f03e',
    },
    'metal_708_forward': {
        'east_statue_hammer': '8511a55b69bc552b71b6a9f354e81e4757a934e973fe55a65e72e1d66b23aa96',
    },
    'peg_204_62_4': {
        'short_local_cookin_smash': 'bee28b3bd51340712f8903770f7f1b839135dfbab4c99c6919244c77d5e95cef',
    },
    'peg_221_41_12': {
        'short_ordinary_ufo_stone': 'c3f81649b015da6a87ad6eafef20e25088c4a6c75c2d2cedd42e2930a15b88ab',
    },
    'wheel_108_chest': {
        'local_fixed_hot_head_wheel': 'ab08f294be9ba44851fff0fd6d35bbcedadc007dbb9a9157573dcdd73de1df64',
    },
    'peg_401_28_30': {
        'hub_490_east_hammer': 'f6f47273606daf8ee98626907e3d777e6a07950aff255a0c330652d8a86fdf72',
        'lower_401_fixed_cupie_hammer': '84fe32009f93f07ba5b64dcb4f3c6ab8eb812e1ec4611f1e0e474e9fd25d576c',
    },
    'peg_411_4_3': {
        'hub_490_east_hammer': '2aae1dd3af1a33c8f1e7d4e12f159f1de3f5a2f8fcd37c4ef6749eb9e44ee13c',
    },
    'peg_510_7_7': {
        'short_flamer_burning': '842ff7aa3205e49d2656f6bdd1e29016008ec145dbf6324652fbde3aa3244643',
        'short_sparky_burning': '92a60d0ef09ef9c8b966ab0e2753f4d07ed7f1e059ef08f7ac0ace702f672289',
    },
    'peg_513_4_7': {
        'local_fixed_foley_hammer': 'c5ad0f8f7c3ef9eae4b356e3e5eab9befb52dc75a1a048792af8d5b3b992fc9b',
        'short_rocky_smash': '9aa73acdfc68877f3954acf322ad01672eef3334b6543793a3a0f97610f3a208',
    },
    'peg_527_18_13': {
        'short_rocky_smash': '900e7dca40ba79c5162a8c8b30bf8637fe703c70f5ef604a3200674ef57954bc',
        'short_upper_foley_hammer': '093492d0a3a12fa9b28e3bb3274ae3bfc20cb005b23a38d70c59989f3ac5bed8',
    },
    'peg_527_56_16': {
        'local_lower_sword_knight_smash': 'feaadba82a7e773f2d8e28178372c8f96fe0cee3824ba7709a7aaa6dcfe968c8',
        'short_rocky_smash': 'dd61c50f3fc7b4a5b67a38cada31ab4bcc47215584cba725fae99439d49d67f3',
        'short_upper_foley_hammer': 'f27b60b91b4afc68314e94c0a0e8ad11caf00f256d3ef09f277cc60e0ab1a86b',
    },
    'peg_605_12_24': {
        'short_lower_foley_hammer': '971a99598f4c7e9d8d042092a9bb3147f1c678b3cb745f9262fe20b0932548eb',
    },
    'peg_816_26_3': {
        'local_bonkers_ufo_bomb': '19761e08186af8d5f79738d77f5a5ff942d20829d15563320ac7f5bf9595b42c',
    },
}
_LATER_PARTS = {
    'mustard_map310_local_kibble': '743a43999ed7279288cba98b7b8ea4ec6ad0544dc0ba4f2471d400370a100465',
    'cabbage_513_528_527_hammer': 'a53d6b89ab52a47df11e79e2e85b4a61e9ebecb3a1d228768c157e319ae19f2a',
    'cabbage_513_528_rocky': 'e54b7669410fda0e4f9adcc46813df68f9fbd94fc80879e1280770a0ac269b8e',
    'cabbage_514_501_510_burning': 'bf9fa1f9c043bddef6fa258adea3cf10e29924ac514ac9eead7ae6331dd5d3d1',
    'metal_141_west_statue_smash': 'c14ec43851f4652001725e1dc89be4e866dc6d7bbf404d0de2e882c32f266b78',
    'metal_557_short_west_burning': '9a31e33e331870859e7400612f8077b917791b90d840f1cde0b89d5afeb023b6',
    'metal_708_east_hammer_carrier': '2928c085e8687a92da2b8dd7b814f5f9baf056e5c71e9416e6ffd151f9828d53',
    'moonlight_east_hammer_feeder': '648a2347ef355c42c301231605c1071f5fe77d91d5e44a4b33e7b52c1c7f0014',
}
_NEW_CATALOG_SHA = '306e238ebf200a0a866cd4a80949336abd19b84cde64928b16201d930365ea5c'
_NEW_SOURCES = ('BOMBAR@0x088C2914', 'GOLEM@0x088BC580', 'WADDLE_DOO@0x088BCCDC')


_CARRY_QUALIFIED_TARGETS = {
    "fuse_126", "fuse_827", "bomb_708_right_c_main", "bomb_708_right_c_dead_end",
    "peg_513_4_7", "peg_527_56_16", "peg_527_18_13", "peg_605_12_24",
}


def before_stock_short_target(row):
    row = before_gsheet_playtest_target(row)
    row = before_conditional_routes_target(row)
    target = row["id"]
    if target in _LATER_GRAPHS:
        row = deepcopy(row)
        for witness, expected in _LATER_GRAPHS[target].items():
            assert digest(row["graphs"].pop(witness)) == expected, (target, witness)
    if target in {"metal_176_goal2_drink", "metal_216_chest", "metal_537_beginning_notes"}:
        row = deepcopy(row)
        if target == "metal_176_goal2_drink":
            row["graphs"]["local"] = historical_main_raw(row["graphs"]["local"], target, "local")
        else:
            expected = {"metal_216_chest": ["peppermint291_local_fixed_smash"],
                        "metal_537_beginning_notes": ["local_fixed_sparky_stone"]}
            assert row.pop("repair_fallback_excludes") == expected[target]
    if target == "wheel_108_chest":
        row = deepcopy(row)
        row["graphs"]["local"] = without_direct_wheel_edge(row["graphs"]["local"])
    if target == "metal_557_goal1_tomato":
        row = deepcopy(row)
        row["graphs"]["local"] = historical_main_raw(row["graphs"]["local"], target, "local")
    # The historical pins predate the opt-in runtime carry rule. Verify the
    # exact current value on the only adopted targets; leave all other fields
    # and targets visible to the historical digest checks.
    if target in _CARRY_QUALIFIED_TARGETS:
        row = deepcopy(row)
        assert row.pop("enforce_standard_carry_limit") is True
    if target == "bomb_517_chocolate":
        row = deepcopy(row)
        assert row.pop("renewable_applicability_graphs") == ["hub2_statues_entry"]
    if target == "metal_216_chest":
        row = deepcopy(row)
        assert digest(row["graphs"].pop("peppermint291_local_missile")) == (
            "b1932a1fb3907326b147b0c97104b74579502730f5dddbf637a50ecb5295dc20")
    for (owner, witness), expected in _NEW_ROUTES.items():
        if target == owner:
            row = deepcopy(row)
            assert digest(row["graphs"].pop(witness)) == expected
    if target in _MOON:
        assert digest(row) == _MOON[target]
        return None
    if target in _PEP:
        row = deepcopy(row)
        assert digest(row["graphs"].pop("bonkers_stock_short")) == _PEP[target]
    return row


def before_stock_short_targets(rows):
    projected = []
    for row in rows:
        target = before_stock_short_target(row["target"])
        if target is not None:
            projected.append({**row, "target": target})
    return projected


def before_stock_short_part(key, part):
    if key in _LATER_PARTS:
        assert digest(part) == _LATER_PARTS[key], key
        return None
    return part
