import json

import pytest

import gate
from colorpage_detector.fingerprint import identity
from colorpage_detector.profiles import PROFILES

MANIFEST = json.loads(gate.PROBES_MANIFEST.read_text())


def test_manifest_describes_the_committed_probes_pdf():
    assert gate.sha256_file(gate.PROBES_PDF) == MANIFEST["sha256"]


@pytest.mark.parametrize("profile", PROFILES)
def test_every_probe_page_gets_its_expected_verdict(profile):
    pages = gate.run_cli(gate.CLI, gate.PROBES_PDF, profile, MANIFEST["sha256"], len(MANIFEST["pages"]),
                         identity().fingerprint)

    assert gate.probe_mismatches(MANIFEST, gate.verdict(pages, len(MANIFEST["pages"]))) == []
