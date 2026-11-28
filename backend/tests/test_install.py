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


CADDY = json.loads((Path(__file__).parent / "fixtures" / "caddy_release.json").read_text())


def test_sslip_names():
    assert install.sslip_name("203.0.113.5") == "203-0-113-5.sslip.io"
    assert install.sslip_name("2a01:4f8::2") == "2a01-4f8--2.sslip.io"
    with pytest.raises(ValueError):
        install.sslip_name("example.com")


def test_remote_target():
    assert install.remote_target("tailscale") == ("tailscale", "")
    assert install.remote_target(" Proxy ") == ("proxy", "")
    assert install.remote_target("203.0.113.5") == ("domain", "203-0-113-5.sslip.io")
    assert install.remote_target("Agents.Example.com") == ("domain", "agents.example.com")
    for bad in ("https://x.com/a", "x.com/a", "two words", "", "localhost", "-bad.com"):
        with pytest.raises(ValueError):
            install.remote_target(bad)


def test_caddyfile_text():
    assert install.caddyfile("agents.example.com") == "agents.example.com {\n\treverse_proxy 127.0.0.1:8001\n}\n"


def test_pick_caddy():
    lin = install.pick_caddy(CADDY, "Linux", "x86_64")
    assert lin["url"].endswith("_linux_amd64.tar.gz") and lin["checksums_url"].endswith("_checksums.txt")
    assert lin["version"] == CADDY["tag_name"].lstrip("v") and lin["name"].endswith("_linux_amd64.tar.gz")
    assert install.pick_caddy(CADDY, "Linux", "aarch64")["url"].endswith("_linux_arm64.tar.gz")
    assert install.pick_caddy(CADDY, "Windows", "AMD64")["url"].endswith("_windows_amd64.zip")
    assert install.pick_caddy(CADDY, "Linux", "mips") is None


def test_read_remote_bad_file(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "REMOTE_FILE", tmp_path / "remote.json")
    assert install.read_remote() == {"mode": "off"}
    (tmp_path / "remote.json").write_text("not json")
    assert install.read_remote() == {"mode": "off"}
    install.write_remote("domain", "a.example.com")
    assert install.read_remote() == {"mode": "domain", "host": "a.example.com"}


def test_backend_env_carries_home():
    assert install.backend_env()["AGENTOS_HOME"] == str(install.HOME)


def _password_home(tmp_path, monkeypatch, env=None, tty=True):
    monkeypatch.setattr(install, "HOME", tmp_path)
    monkeypatch.setattr(install, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.delenv("AGENTOS_PASSWORD", raising=False)
    if env is not None:
        monkeypatch.setenv("AGENTOS_PASSWORD", env)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty, raising=False)


def test_unattended_remote_needs_password(tmp_path, monkeypatch):
    _password_home(tmp_path, monkeypatch)
    assert install.set_password(interactive=False) is False
    assert not (tmp_path / "auth.json").exists()


def test_password_too_short(tmp_path, monkeypatch):
    _password_home(tmp_path, monkeypatch, env="short")
    assert install.set_password(interactive=False) is False
    assert not (tmp_path / "auth.json").exists()


def test_password_from_env_is_written(tmp_path, monkeypatch):
    _password_home(tmp_path, monkeypatch, env="long-enough-password")
    assert install.set_password(interactive=False) is True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import auth
    assert auth.Auth(tmp_path).check_password("long-enough-password", "1.1.1.1") == (True, 0)


def test_caddy_checksum_match(tmp_path):
    import hashlib
    f = tmp_path / "caddy_2.11.9_linux_amd64.tar.gz"
    f.write_bytes(b"caddy archive")
    good = hashlib.sha512(b"caddy archive").hexdigest()
    sums = f"{'0' * 128}  caddy_2.11.9_windows_amd64.zip\n{good}  caddy_2.11.9_linux_amd64.tar.gz\n"
    assert install.sha512_ok(f, sums, f.name)
    assert not install.sha512_ok(f, sums.replace(good, "1" * 128), f.name)
    assert not install.sha512_ok(f, f"{'0' * 128}  other.tar.gz\n", f.name)


def test_remote_url_modes(tmp_path, monkeypatch):
    import subprocess as sp
    monkeypatch.setattr(install, "REMOTE_FILE", tmp_path / "remote.json")
    assert install.remote_url() is None
    install.write_remote("domain", "h.example.com")
    assert install.remote_url() == "https://h.example.com"
    install.write_remote("proxy")
    assert install.remote_url() is None
    install.write_remote("tailscale")
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 0, stdout='{"Self": {"DNSName": "vps.tail1234.ts.net."}}', stderr=""))
    assert install.remote_url() == "https://vps.tail1234.ts.net"


def test_remote_off_keeps_password_while_still_reachable(tmp_path, monkeypatch):
    _password_home(tmp_path, monkeypatch, env="long-enough-password")
    monkeypatch.setattr(install, "REMOTE_FILE", tmp_path / "remote.json")
    install.set_password(interactive=False)
    install.write_remote("tailscale")
    monkeypatch.setattr(install, "YES", True)                     # unattended: would remove the password by default
    monkeypatch.setattr(install, "kill", lambda *a: False)
    monkeypatch.setattr(install, "privileged", lambda *a, **k: False)
    monkeypatch.setattr(install, "run", lambda *a, **k: False)    # 'tailscale serve off' refused
    monkeypatch.setattr(install, "tailscale_serving", lambda: True)
    install.remote_off()
    assert (tmp_path / "auth.json").exists()                     # still reachable over the tailnet: the password stays
    monkeypatch.setattr(install, "tailscale_serving", lambda: False)
    install.write_remote("tailscale")
    install.remote_off()
    assert not (tmp_path / "auth.json").exists()


def test_caddy_failure_does_not_stop_agentos(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "CADDY", tmp_path / "missing-caddy")
    monkeypatch.setattr(install, "install_caddy", lambda: False)
    assert install.ensure_caddy() == "failed"                     # a warning, not a stop: the dashboard still starts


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


# ---------- sign-in offer ----------
def test_offer_signin_lists_when_not_interactive(monkeypatch, capsys):
    import cli
    import signin
    monkeypatch.setattr(cli, "_which", lambda v: "/bin/codex" if v == "codex" else None)
    monkeypatch.setattr(signin, "status", lambda v: "signed_out")
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: pytest.fail("must not start a sign-in"))
    assert install.offer_signin(False) == ["OpenAI Codex"]
    assert "Usage > Agent accounts" in capsys.readouterr().out


def test_offer_signin_runs_the_login_when_interactive(monkeypatch):
    import cli
    import signin
    ran = []
    monkeypatch.setattr(cli, "_which", lambda v: "/bin/cursor" if v == "cursor" else None)
    monkeypatch.setattr(signin, "status", lambda v: "signed_out")
    monkeypatch.setattr(install, "ask", lambda q, d=True: True)
    monkeypatch.setattr(install.subprocess, "run", lambda argv, **k: ran.append((argv, k["env"]["NO_OPEN_BROWSER"])))
    install.offer_signin(True)
    assert ran == [(["/bin/cursor", "login"], "1")]


def test_offer_signin_skips_without_backend(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "signin", None)  # import fails, as when backend files are missing
    assert install.offer_signin(False) == []
    assert "skipped" in capsys.readouterr().out.lower()


def test_backend_env_names_the_dev_server_only_in_dev_mode():
    assert install.backend_env(dev=True)["AGENTOS_DEV_ORIGIN"] == "http://localhost:3000"
    assert "AGENTOS_DEV_ORIGIN" not in install.backend_env()


def test_offer_signin_survives_ctrl_c(monkeypatch):
    # Ctrl+C cancels the agent's sign-in; the console sends it to the installer too, which must carry on
    import cli
    import signin
    monkeypatch.setattr(cli, "_which", lambda v: "/bin/codex" if v == "codex" else None)
    monkeypatch.setattr(signin, "status", lambda v: "signed_out")
    monkeypatch.setattr(install, "ask", lambda q, d=True: True)

    def interrupted(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(install.subprocess, "run", interrupted)
    assert install.offer_signin(True) == ["OpenAI Codex"]
