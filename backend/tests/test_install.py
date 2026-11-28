# The installer's pure logic: which MongoDB build to download, and the change detection that skips finished work.
# Run: python -m pytest tests/test_install.py -n 0
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import install  # noqa: E402

FEED = json.loads((Path(__file__).parent / "fixtures" / "mongodb_current.json").read_text())


@pytest.mark.parametrize("osr,expected", [
    ({"ID": "ubuntu", "VERSION_ID": "24.04"}, ["ubuntu2404", "ubuntu2204", "ubuntu2004"]),
    ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "VERSION_ID": "22", "UBUNTU_CODENAME": "jammy"}, ["ubuntu2204", "ubuntu2004"]),
    ({"ID": "pop", "ID_LIKE": "ubuntu debian", "VERSION_ID": "22.04", "UBUNTU_CODENAME": "jammy"}, ["ubuntu2204", "ubuntu2004"]),
    ({"ID": "debian", "VERSION_ID": "12"}, ["debian12", "debian11"]),
    ({"ID": "kali", "ID_LIKE": "debian", "VERSION_ID": "2024.1"}, ["debian12", "debian11"]),
    ({"ID": "rhel", "VERSION_ID": "9.4", "ID_LIKE": "fedora"}, ["rhel93", "rhel90"]),
    ({"ID": "rocky", "VERSION_ID": "8.9", "ID_LIKE": "rhel centos fedora"}, ["rhel8", "rhel80"]),
    ({"ID": "almalinux", "VERSION_ID": "10.0", "ID_LIKE": "rhel centos fedora"}, ["rhel10"]),
    ({"ID": "amzn", "VERSION_ID": "2023"}, ["amazon2023"]),
    ({"ID": "opensuse-leap", "ID_LIKE": "suse opensuse", "VERSION_ID": "15.6"}, ["suse15"]),
    ({"ID": "arch"}, []),
])
def test_linux_targets(osr, expected):
    assert install.mongo_targets("Linux", osr) == expected


def test_windows_target():
    assert install.mongo_targets("Windows", {}) == ["windows"]


def test_pick_prefers_the_8_0_line():
    p = install.pick_mongo(FEED, "Linux", "x86_64", {"ID": "ubuntu", "VERSION_ID": "24.04"})
    assert p["version"].startswith("8.0.") and p["target"] == "ubuntu2404" and p["url"].endswith(".tgz") and len(p["sha256"]) == 64
    w = install.pick_mongo(FEED, "Windows", "AMD64", {})
    assert w["version"].startswith("8.0.") and w["url"].endswith(".zip") and "windows" in w["url"]


def test_pick_falls_back_to_newer_release_when_8_0_has_no_build():
    p = install.pick_mongo(FEED, "Linux", "x86_64", {"ID": "ubuntu", "VERSION_ID": "26.04"})
    assert p["target"] == "ubuntu2604" and p["version"].startswith("9.")   # 8.0 has no 26.04 build: the newest release has one
    old = install.pick_mongo(FEED, "Linux", "x86_64", {"ID": "debian", "VERSION_ID": "11"})
    assert old is None                                                       # nothing in this trimmed feed builds for Debian 11


def test_pick_arm_and_unsupported():
    arm = install.pick_mongo(FEED, "Linux", "aarch64", {"ID": "ubuntu", "VERSION_ID": "22.04"})
    assert arm and "aarch64" in arm["url"]
    assert install.pick_mongo(FEED, "Linux", "x86_64", {"ID": "arch"}) is None


def test_files_hash_changes_with_content(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.js").write_text("one")
    first = install.files_hash([tmp_path / "src"])
    assert install.files_hash([tmp_path / "src"]) == first
    (tmp_path / "src" / "a.js").write_text("two")
    assert install.files_hash([tmp_path / "src"]) != first
    (tmp_path / "src" / "a.js").write_text("one")
    (tmp_path / "src" / "b.js").write_text("")
    assert install.files_hash([tmp_path / "src"]) != first
