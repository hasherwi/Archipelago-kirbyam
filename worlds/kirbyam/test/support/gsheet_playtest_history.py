"""Strict projection of the #1058 / #1043 / #1112 playtesting graph additions."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


_ADDED_GRAPHS: dict[str, dict[str, str]] = {
    "metal_557_goal1_tomato": {
        "local_missile": "e3b5d05431ba7da6137d4e7585831a5ade4216c8044ab0a943704a7a8ec04051",
        "local_ufo": "6ba492a724b2a5f172143abbe6deae212a032e862b45ea634ecd794537f2b579",
        "short_sparky_throw": "4135db077d3e8d4a790767f5465385bd66e5695e71c201828731a9237fe30bf5",
        "central_master": "26acfbb1b27c587acd953c9f874d31341e448009f0645371457f10d7ad9b8bb3",
    },
    "metal_176_goal2_drink": {
        "local_missile": "a8ed0d0bbdd36b98247f584fa4b3ea44e3d9ca6faa0f6e691c5305590c5dd225",
        "local_smash": "854e33c125fdfac16734534e24e433a541972da40ddc526ab45254ee5283dc74",
        "local_ufo": "a43864e62c8cf0b7b50838ba833ae4a1e5dc78bc3f04334156082e2f343cce3a",
        "central_master": "273772d5e56360f633e0b9a0e9d3d65c04121340778a1ca45b22fd36d1829c0f",
    },
    "metal_537_beginning_notes": {
        "local_fixed_sparky_hammer": "56cc3b703dad1bbeea584627e5f21a669e78f1c0d064b49e57db9d1a4da8d5e2",
        "central_master": "1e6aeeb7af6e6ca9c1a7c3a12a411a1f926d92db617c56832b42cd4f4c74cd70",
    },
    "metal_141_left_forward": {
        "local_lower_hammer": "b0435f546474ee3dac8b7d8054d460ff63be37810201f9240632bc5599c4a62b",
        "local_lower_missile": "a8d333a8ebf85ddbd96b016829ff95a578191799caf3c1b12e268edb898dda4e",
        "local_lower_ufo": "b3a205d2bba593e43eba355a5286b8c2a0a15207db9ff83eb7742806b3cfe61f",
        "central_master": "863c2394f0e61122964584ee68b1bf4e6c591f0982885fc74627873e1ad17a73",
    },
    "metal_141_right_forward": {
        "lower_carry_hammer": "5d6d0d20e8d58a76376fca6bb5010dbc5da51e2684ecc8b50943f80678575b1f",
        "lower_carry_missile": "b1aa0a3b0e5323c07fdc883a7d94841d529490c5ee2fc281ae82e857ffe66722",
        "lower_carry_ufo": "50f213cfa1c1a2f1d1de878aea233ff83f26c368350c2b93ad792b0f4d369806",
        "local_snooter_throw": "96be8be89910386f02e56bf687bd0098b6c07e3d8d6c0abf20afdc3f474b1175",
        "central_master": "fbacb8ea0e3f16ec33a049126ed73a1113e17cecf8cc80c7ac85f3a95446bbe6",
    },
    "metal_707_to_712": {
        "local_doo_ufo": "da15a7082ecddc698d6b1807ff2dfbcf905861558fe9fc4a715b67811db5f981",
        "central_master": "1255d5891f7d712807156107a0776ea14be3cffec3a37cfad8cbbf7aa317663a",
    },
    "metal_742_sparerib": {
        "clean_carry_hammer": "2484cdba073497dce7d249fbfe6f62e9c4109955f44e4aac7bde6ef2517e6d5d",
        "clean_carry_missile": "d81d36e12d2f5cb287527e44544efc65b4a453382cea70f0ca6a07fa0b5bff22",
        "clean_carry_smash": "52326b7ca158106fe46f6c52cf1593ab846b554f7d95cc31bb5f130db7d50cb0",
        "clean_carry_ufo": "5df6e19ac2ce423c0386be922b85d40eaaa9e69d41aad785d48bd82488fcd1f1",
        "central_master": "2900b28255107c5c16407cf617a30aad36684e3905bbac7c0a3493322a51ca37",
    },
    "metal_742_lower_to_warp": {
        "clean_carry_hammer": "72f9a5d5ae45cdc80772b168bc2c9ab3d8548ee104ff29b8ccd8c0c9d4ad73ab",
        "clean_carry_missile": "3b98b973a3b39beb102be5b830c3f16e0e323e7e18040a87d9cbe9934bac49e6",
        "clean_carry_smash": "6660055d00c83e49121d3234311758ea58945f1b7f820dfea79f03dfd0f7b7fd",
        "clean_carry_ufo": "42ad54f5c4a3ffebee84ab66b5c3f6f8bd883c741e59930bafd8eb97a17eaa98",
        "central_master": "373de807abec242ff04aba4857ecb4e1678998577c2fab1aaac866cc09a5384c",
    },
    "bomb_517_chocolate": {
        "central_master": "385eb19b46b12cb0a8ad878b8deab026b03caf416022cf0d3db798298f3e99b0",
    },
    "switch_310_mustard_map": {
        "hub4_ice_entry": "c2b2cb9de877b293fc8f9f253cb9110e1186a7b9439512c65eac37210534ba99",
        "hub4_fighter_1hp_entry": "08301f1ba6b4ab3876de691b94baf917fe3b59a0c3e6d75d0cd520f2f92c7965",
        "central_master": "1967a36019e9790c2801e2b89d3d553a44556c8b84557a2a5c39e6e3bc9873fc",
        "hub4_kibble_ice_entry": "d3b154dfa7e7d996ecf42cda789e983ebcf36e20d98bef99868f8990c06e18c8",
        "hub4_kibble_fighter_1hp_entry": "b0ec2f2dbbb0f14d0f0579bdf7fe298987783752120f6caaee56e48f474740c9",
    },
    "fuse_323": {
        "cannon_entry_crash": "4497413bbfd26d97ec68206465386d44a196e046d715b55b74d7b28a80236045",
        "central_master": "d519baae91526678542d1abdb8dd0c8d9ca3e92bdef95bc78a5e5e6b9af74a95",
    },
    "bomb_719_room13": {
        "room5_ufo_entry": "6b49f608179a612e65f3c02be63f8bd72f379dc8e1a8b8e60fb8d6e02973c2b1",
        "room5_ice_entry": "fe1e2da2fa28c6523272d3899673680c4741f817b263bac4780068b49ab31dfb",
        "room5_smash_entry": "42d831c45735e1a4df8febc402b7e202fb93e54f13280970e4a3f76a376cbfb2",
    },
    "frozen_825_sound_effects": {
        "crash_entry": "4aed2632faa1e47ac1badd7246644e0ec731bd1a8e364be323f17e10301fd36d",
        "fighter_1hp_entry": "43eea63e39d32adef992c08b39e558611963cb7a13b6b127af5a736b8ba9ffe2",
    },
    "fuse_827": {
        "upper_entry_crash": "5b0f01c1c8a8150385a853023bfcd06ca8b39643559e60fc8212aaa18d61aa64",
        "central_master": "c30adc8f24f55c4156af96e9ae14b1f1e96467e7f2210dff40e0931cf70bf26c",
    },
    "metal_205_to_209_top": {
        "short_fixed_bonkers_missile": "7dde1ed53f116a575051fc0e25720294985380cb5653c68ef2ef3c82dc100bf0",
        "short_fixed_bonkers_smash": "cd15c8475bb8d6786f6a4554dadf5902b859be9591ec8decf45cc52a802fe9dd",
        "central_master": "54cbc92837df2417a8806dd2f3d7c0096d6effaf502d6f0fcb753e4e0de958d0",
    },
    "metal_228_chest": {
        "bonkers_short_burning": "e8f1211d943f1c50e0860f4c22f33bb44f446e2b0665db64a39fe76d47e20356",
        "bonkers_short_missile": "071facde0ba81e2543277cf06fd187333cf4a88ba475f63b1ed7812e73f30c7c",
        "bonkers_short_smash": "9e6ab4c28bbe42ef0de88d804d9237b84dc33d1b87c3b2c3d052340e5afb4820",
        "bonkers_short_ufo": "46fddcac4b2d40995fcc542f33715a8755ec18825437482f58599ad8c3b3a331",
        "central_master": "856dde657357445ca0a7a5a8408cec094cfbef88e916d685383816a3ed1b41e9",
    },
    "metal_229_left1up": {
        "bonkers_short_burning": "219ac6f79ed355bcdb94377d7e150422bfb5f5e3b08c63874e498ff11370afe3",
        "bonkers_short_missile": "76da71dd038409b8aa500aa41b6124afca0dfcf8eb3306eb90c392130e986cae",
        "bonkers_short_smash": "691b1f29ae29333653340718598324590d96f8fef8e15f1812517c19f83af340",
        "bonkers_short_ufo": "e5355d938fd33b9c2b67e566dd3fad8354d73d8f07eefb6ebe012ff754543638",
        "central_master": "50ee77c1f1be63a33a61fd141ffce6acdd17c5ab37fb9760eca754356137b840",
    },
    "metal_216_chest": {
        "central_master": "83119554074e6907c98565042e7f8769a6afe1e06e52bd52349632f798817cb2",
    },
    "fuse_502": {
        "local_crash": "1119fed82fb8a025f5a05a598963ee90b51e44b4a636ce9c5dfd83f48d1ecc9f",
        "central_master": "d6031180ded8c80a075dc254e292d4fdd5d9ee31197baa0dd17f24609ac6293b",
    },
    "metal_141_left_reverse": {
        "central_master": "d295b18408ad8baab1a37779123afadf3f3aa9fe9b7a2c259f2af302ca716be1",
    },
    "metal_708_forward": {
        "central_master": "eb60ef6dcde8bb3de7ea0beb727683c7b72961025f152d09cce614cff1250efa",
    },
    "metal_708_743_main": {
        "central_master": "fd12eea436394fb037781cbfcd432049e0700b7a7276dc78c5318639bc26bc2f",
    },
    "metal_708_743_dead_end": {
        "central_master": "39d14be0e5480b1acad997a76c1dfccfac9572f01b56322ddf8cbe591f581ed5",
    },
    "peg_411_4_3": {
        "central_master": "fc2d77abf613f74f35508b0c2f24b1c0fd492d0238d93c4d6d558fbfe13e9b9c",
    },
    "peg_401_28_30": {
        "central_master": "6a9b46f8fe3c090c7b99a0c1bd6617248574d993deb1ea60403c7f129ee3c256",
    },
    "peg_513_4_7": {
        "central_master": "d09141432863ad36a17dadd0b44d8ccb3cbcb93c067d412ef25582353fbc089d",
    },
    "peg_527_18_13": {
        "central_master": "e1c114db1828bfe3bbcbfe15a62dc1e17aeb29772fe8cafae5197dc4c4f0c4fb",
    },
    "peg_527_56_16": {
        "central_master": "3434b638faea4c8b0a704cbb36e5683d7a94daab125c0c9e42f2f495d7d6e2b4",
    },
    "peg_204_62_4": {
        "central_master": "ad601c1e53d8661a11ab8c38b372a91e1a87c911899f48ab2fd4e0506e378c8f",
    },
    "peg_510_7_7": {
        "central_master": "fc5d8c1d61784ba9a5cf5d9b6f7efab3c6a8df62b2d5fba506fcf3456e1d7ddf",
    },
    "peg_605_12_24": {
        "central_master": "b31f1ab132f5bcdc8ca03d6e605509195931ebe2de26193fde159da5e5e42162",
    },
    "peg_149_35_18": {
        "central_master": "c2347aeba560266307e106b9b8de5ba2d46f6ac195ee28e3566472df242abbf0",
    },
    "peg_221_41_12": {
        "central_master": "adbc979f16d0aa22c2d34e1573fb7c9b59a65711d10c64805341fee5bf54a32b",
    },
    "peg_816_26_3": {
        "central_master": "dd8dc3b808c2d2a065c76f1385fc1689cf927b58f17e064f326b7d6f32f9131c",
    },
    "rope_143_23_14": {
        "central_master": "7461a79e80fb9a0fe1e3cc9e54fdcce698e7d7a4eba7fda4da8c4482b2366581",
    },
    "rope_227_20_12": {
        "central_master": "08782a92e0592e1b6fc4349c9e13255b84b7f07da788ae93626195703d1a6837",
    },
    "rope_228_11_21": {
        "central_master": "fed692d45d9e9f38b926cd73d137fdb3128c75173593eea3967dbbd4baad0a93",
    },
    "rope_217_6_5": {
        "central_master": "06f1527ddf4b14ed471f12238cdcfe67284d3005ec7c6b43c98c75770c5f9628",
    },
    "rope_316_35_5": {
        "central_master": "45ab0dcd586a46bc7cb10a754dd479eecb510d4ec047616865427516a0345e99",
    },
    "rope_553_26_7": {
        "central_master": "7258104b7203818ed90737544156944127221a3d877d1e9c2bab64b30c28ec85",
    },
    "fuse_126": {
        "central_master": "52389674b01710401e2b1bcfef0a0cc68222b562f160b3e1bcf4164ed21883ac",
    },
    "bomb_402_candy_chest": {
        "central_master": "ecec24cb02b10e8d8110120746d2eb60504db4367da3ec9cffed896e8c8e8301",
    },
}

_ADDED_ADVANCED: dict[str, list[str]] = {
    "switch_310_mustard_map": ["hub4_fighter_1hp_entry", "hub4_kibble_fighter_1hp_entry"],
    "frozen_825_sound_effects": ["fighter_1hp_entry"],
}


_RESTORED_TARGET_FIELDS: dict[str, dict[str, Any]] = {
    "switch_310_mustard_map": {
        "requires_any_guaranteed_source": [
            {"source_key": "TWISTER", "abilities": ["UFO", "Crash", "Cupid", "Cutter"]},
            {"source_key": "SIR_KIBBLE", "ability": "Cutter"},
        ],
    },
    "bomb_517_chocolate": {
        "requires_any_guaranteed_source": [
            {
                "source_key": key,
                "abilities": [
                    "Beam", "Smash", "Fire", "Missile", "Parasol",
                    "Spark", "Ice", "Sword", "Fighter", "UFO",
                ],
            }
            for key in ("WADDLE_DOO", "STATUE:353906", "STATUE:353901")
        ],
        "renewable_applicability_graphs": ["hub2_statues_entry"],
    },
}

_ADDED_ENFORCE_CARRY: frozenset[str] = frozenset({
    "metal_141_left_forward",
    "metal_141_right_forward",
    "metal_707_to_712",
})
_ADDED_MODE_CARRY: frozenset[str] = frozenset({
    "bomb_719_room13",
    "frozen_825_sound_effects",
    "metal_141_left_reverse",
    "metal_176_goal2_drink",
    "metal_205_to_209_top",
    "metal_228_chest",
    "metal_229_left1up",
    "metal_537_beginning_notes",
    "metal_557_goal1_tomato",
    "metal_742_lower_to_warp",
    "metal_742_sparerib",
    "peg_149_35_18",
    "peg_221_41_12",
    "peg_401_28_30",
    "peg_510_7_7",
    "peg_816_26_3",
    "rope_217_6_5",
    "rope_316_35_5",
    "rope_553_26_7",
    "wheel_108_chest",
})


_CARROT_YELLOW_HISTORICAL_ACTIVATION: dict[str, Any] = {
    "source_region": "REGION_CARROT_CASTLE/ROOM_5_14",
    "guaranteed_source": {"source_key": "SPARKY", "ability": "Cupid"},
    "policy_sha256": "a93917a41ac7c0e90b6260583208111436609b5bc31bb09c808936de09f6c538",
    "fixture_options": {
        "ability_randomization_mode": 1,
        "ability_gating": 0,
        "ability_randomization_statues": 0,
        "minimum_health": 6,
        "maximum_health": 6,
        "enemy_health_multiplier": 100,
        "area_keys": 0,
        "room_sanity": 1,
        "advanced_logic": 0,
    },
    "fixture_only_options": ["minimum_health", "maximum_health", "enemy_health_multiplier"],
    "any_boolean_options": ["room_sanity", "ability_gating"],
    "physical_minor_check": True,
}
_CARROT_YELLOW_ADDED_GRAPHS: dict[str, str] = {
    "room14_cupid_entry": "8d31e3e55ab92f823b363ec2c4ee94440b566b1824f39be44450cae5a9937737",
    "stock_cupid_5_13": "badaa90498fbcdc0dc0be8b32acc9e13bb7618d27775f3bc8931318e3bb05fc7",
    "copy_room_statues": "80b21d050723210987d5318ccc469084c024b44ea57c09091fd15590f2f62ba4",
}


def before_gsheet_playtest_target(row: dict[str, Any]) -> dict[str, Any]:
    target = row["id"]
    if target == "bomb_733_yellow":
        result = deepcopy(row)
        removed = {name: result["graphs"].pop(name) for name in _CARROT_YELLOW_ADDED_GRAPHS}
        for name, expected in _CARROT_YELLOW_ADDED_GRAPHS.items():
            assert _digest(removed[name]) == expected, (target, name)
        assert "requires_guaranteed_source" not in result
        assert "conditional_routes" not in result
        result["requires_guaranteed_source"] = {"source_key": "SPARKY", "ability": "UFO"}
        result["conditional_routes"] = [{
            "contract": "carrot_yellow_cupid",
            "activation": deepcopy(_CARROT_YELLOW_HISTORICAL_ACTIVATION),
            "witnesses": [{"graph": removed["room14_cupid_entry"]}],
        }]
        return result
    if (target not in _ADDED_GRAPHS and target not in _ADDED_ADVANCED
            and target not in _RESTORED_TARGET_FIELDS and target not in _ADDED_ENFORCE_CARRY
            and target not in _ADDED_MODE_CARRY):
        return row
    result = deepcopy(row)
    for witness, expected in _ADDED_GRAPHS.get(target, {}).items():
        assert _digest(result["graphs"].pop(witness)) == expected, (target, witness)
    if target in _ADDED_ENFORCE_CARRY:
        assert result.pop("enforce_standard_carry_limit") is True, target
    if target in _ADDED_MODE_CARRY:
        assert result.pop("enforce_standard_carry_limit_modes") == [0], target
    if target in _ADDED_ADVANCED:
        adv = result.get("advanced_graphs", [])
        expected_adv = _ADDED_ADVANCED[target]
        assert adv[-len(expected_adv):] == expected_adv, (target, adv)
        remaining = adv[: len(adv) - len(expected_adv)]
        if remaining:
            result["advanced_graphs"] = remaining
        else:
            result.pop("advanced_graphs")
    if target in _RESTORED_TARGET_FIELDS:
        for field, value in _RESTORED_TARGET_FIELDS[target].items():
            assert field not in result, (target, field)
            result[field] = deepcopy(value)
    return result


def rooms_before_gsheet_playtest(rooms: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(rooms)
    for room in result.values():
        traversal = room.get("traversal", {})
        if "targets" in traversal:
            traversal["targets"] = [before_gsheet_playtest_target(row) for row in traversal["targets"]]
        for sub in room.get("logical_subregions", {}).values():
            sub_trav = sub.get("traversal", {})
            if "targets" in sub_trav:
                sub_trav["targets"] = [before_gsheet_playtest_target(row) for row in sub_trav["targets"]]
    return result


EXPANDED_CENTRAL_MASTER_TARGETS: frozenset[str] = frozenset({
    "metal_141_left_reverse",
    "metal_708_forward",
    "metal_708_743_main",
    "metal_708_743_dead_end",
    "peg_411_4_3",
    "peg_401_28_30",
    "peg_513_4_7",
    "peg_527_18_13",
    "peg_527_56_16",
    "peg_204_62_4",
    "peg_510_7_7",
    "peg_605_12_24",
    "peg_149_35_18",
    "peg_221_41_12",
    "peg_816_26_3",
    "rope_143_23_14",
    "rope_227_20_12",
    "rope_228_11_21",
    "rope_217_6_5",
    "rope_316_35_5",
    "rope_553_26_7",
    "fuse_126",
    "fuse_827",
    "fuse_502",
    "fuse_323",
    "bomb_402_candy_chest",
})


def omit_expanded_central_master_routes(monkeypatch: Any) -> None:
    """Replay pre-expansion minimal-fill fixtures without the 26 later central_master routes."""
    from ...traversal_data import room_traversal_targets
    from ...traversal_rules import extra_traversal_targets

    for row in (*extra_traversal_targets(), *room_traversal_targets("peg")):
        if row["id"] in EXPANDED_CENTRAL_MASTER_TARGETS and "central_master" in row["graphs"]:
            monkeypatch.delitem(row["graphs"], "central_master")
