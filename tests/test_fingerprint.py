from colorpage_detector.fingerprint import fingerprint_of, identity, package_sources

SOURCES = {"a.py": b"x"}


def test_fingerprint_framing_is_stable():
    assert fingerprint_of(SOURCES, "1.28.2") == "905cd1f9395dadba6ce0988403b2632faffab7beebc4f5348d748506de583e23"


def test_every_input_changes_the_fingerprint():
    base = fingerprint_of(SOURCES, "1.28.2")

    assert fingerprint_of({"a.py": b"y"}, "1.28.2") != base
    assert fingerprint_of({"b.py": b"x"}, "1.28.2") != base
    assert fingerprint_of(SOURCES, "1.28.3") != base
    assert fingerprint_of({"a.py": b"x", "b.py": b""}, "1.28.2") != base


def test_moving_bytes_between_files_changes_the_fingerprint():
    assert fingerprint_of({"a.py": b"xy", "b.py": b""}, "1.28.2") != fingerprint_of({"a.py": b"x", "b.py": b"y"},
                                                                                    "1.28.2")


def test_file_order_does_not_matter():
    assert fingerprint_of({"a.py": b"1", "b.py": b"2"}, "1.28.2") == fingerprint_of({"b.py": b"2", "a.py": b"1"},
                                                                                    "1.28.2")


def test_sources_are_the_package_modules():
    assert set(package_sources()) == {"__init__.py", "detect.py", "fingerprint.py", "profiles.py", "report.py"}


def test_mupdf_version_comes_from_the_loaded_binding():
    assert identity().mupdf == "1.28.2"
