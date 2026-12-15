"""Remove only the exact migrated profiles from frozen historical target pins."""
from copy import deepcopy

from .kibble310_history import digest

_AUTHORED = {'switch_533_room16': '84f89152f578286ea8976706cae7b5f7d8fa3a85c83c67b625f0c897587e98a9', 'bomb_733_yellow': '99c9e1aed71ea20a3c8f83d137b41b67ba01dc64664f2641401fc31c71af2424', 'bomb_402_candy_chest': 'bf9fb7fe9dc305529c1e85cfc03a6e8f6de4b17fb55dce8b2fbf18b4c052ed77'}
_AUTHORED["switch_310_mustard_map"] = "9b25b5323c4d6137c5038764d8833e1da5547a63bd1ac2b5f1fe253a3f127d5d"
_AUTHORED["wheel_108_chest"] = "dcb880961e3f0189cabfa2ef1bf2dde70b249295a982b568e8ea4016d6103fa6"


def _restore_recorded_options(profile):
    """Reverse the known option cleanup without relaxing witness hash checks."""
    name = profile["contract"]
    activation = profile["activation"]
    if name in ("rainbow_wheel_race_west_live_statue", "mustard_map_hub4_live_cutter", "carrot_yellow_cupid"):
        options = activation["fixture_options"]
        assert "one_hit_mode" not in options
        options["one_hit_mode"] = 0
    if name == "carrot_yellow_cupid":
        # The live pin uses v1.0.0 options; the frozen evidence includes old Minny.
        assert activation["policy_sha256"] == "a93917a41ac7c0e90b6260583208111436609b5bc31bb09c808936de09f6c538"
        activation["policy_sha256"] = "1b5321f57d0ed75ed938aaeda8889ab5c9d5439a3cac7c6df5a5b634bdb21ac0"
        assert activation["fixture_only_options"] == ["minimum_health", "maximum_health", "enemy_health_multiplier"]
        activation["fixture_only_options"] = ["minimum_health", "maximum_health", "one_hit_mode"]
    if name == "mustard_map_local_kibble_fire":
        assert activation == {"fixed_source_modes": [1], "requires_guaranteed_witness": True}
        del activation["requires_guaranteed_witness"]
        activation["fixture_options"] = {"enemy_health_multiplier": 100}


def before_conditional_routes_target(row):
    if row["id"] not in _AUTHORED:
        assert "conditional_routes" not in row
        return row
    projected = deepcopy(row)
    profiles = projected.pop("conditional_routes")
    for profile in profiles:
        _restore_recorded_options(profile)
    if row["id"] == "switch_533_room16":
        later = {
            "mustard_room_4_16_stock_fire": "9f909e51aa01af5df8fb40dbd45608c8ab0bf3700641fe892ef0529c0cab3db5",
            "mustard_room_4_16_stock_statue_ufo": "d89beee5427f15c411dcb952bdb87b3e0a403cbf0ae74ab0524a9fce1719065a",
            "mustard_room_4_16_stock_statue_bomb": "66f67ef4659e1bd09cfb052eb2ba34b3298b3fc56dffe5e7e0c78aa3cbc699c2",
            "mustard_room_4_16_live_statue": "2e5fa06323e74c4be172ba2ce36252f7f45329337ca44058fe2f69a69ca2cce3",
        }
        observed = {profile["contract"]: digest(profile) for profile in profiles
                    if profile["contract"] in later}
        assert observed == later
        profiles = [profile for profile in profiles if profile["contract"] not in later]
    if row["id"] == "switch_310_mustard_map":
        fire, = (profile for profile in profiles if profile["contract"] == "mustard_map_local_kibble_fire")
        assert digest(fire) == "74e15ddcfd09140bc6f22f2d0c05bdd613fce2f3345820d5fdd320a18a56a7da"
        profiles.remove(fire)
    if row["id"] == "bomb_733_yellow":
        routes = [route for profile in profiles for witness in profile["witnesses"]
                  for route in witness["graph"]["routes"]
                  if (route["from"], route["to"]) == ("bomb_733_yellow:ladder_top",
                                                      "bomb_733_yellow:lower_source")]
        assert len(routes) == 1 and routes[0].pop("movement") == "ladder"
        routes = projected["graphs"]["room14_entry"]["routes"]
        ladder, = (route for route in routes if route["from"] == "bomb_733_yellow:ladder_top"
                   and route["to"] == "bomb_733_yellow:lower_source")
        assert ladder.pop("movement") == "ladder"
    assert digest(profiles) == _AUTHORED[row["id"]]
    return projected
