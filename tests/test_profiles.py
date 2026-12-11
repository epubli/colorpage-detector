import re

from colorpage_detector.profiles import PROFILES


def test_an_alias_is_gated_on_the_truth_of_its_target():
    assert [(p.name, p.truth) for p in PROFILES.values()] == [
        ("cpi", "cpi"), ("zeitfracht", "zeitfracht"), ("amazon-pod", "cpi"), ("elanders", "cpi")]


def test_aliases_name_a_profile_that_is_no_alias():
    for profile in PROFILES.values():
        if profile.alias_of is not None:
            assert PROFILES[profile.alias_of].alias_of is None, profile.name


def test_names_can_be_directory_names():
    for name, profile in PROFILES.items():
        assert profile.name == name
        assert re.fullmatch(r"[a-z][a-z0-9-]*", name), name
