#!/usr/bin/env python3
"""Install and run AgentOS (Agent Company) on Windows or Linux. Needs only Python 3.11+ to begin with.

    agentos install              set everything up (safe to run again), then offer to start
    agentos start                start and open the dashboard (add --background to run without a window)
    agentos stop                 stop it
    agentos status               what is running and what was found
    agentos update               get the latest version and rebuild what changed
    agentos autostart on|off     start AgentOS when you log in
    agentos remote on|off        open AgentOS to your other devices (HTTPS + your password), or close it again
    agentos password             set or change the owner's password (signs out every browser)

Type `agentos` as .\agentos in Windows PowerShell and ./agentos on Linux; `python install.py <command>` works everywhere.
Options: --background, --no-browser, --dev (dashboard dev server on :3000), --docker (MongoDB in Docker),
--with-emergent (built-in Emergent models), --no-env (leave backend/.env to you), --yes (accept every default),
--remote <domain|ip|tailscale|proxy> (turn on remote access without questions; the password comes from AGENTOS_PASSWORD).
"""
import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
WIN = os.name == "nt"
VENV_PY = BACKEND / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
HOME = Path(os.environ.get("AGENTOS_HOME") or Path.home() / ".agentos")
MONGO_HOME, LOGS, RUN = HOME / "mongodb", HOME / "logs", HOME / "run"
MONGOD = MONGO_HOME / "bin" / ("mongod.exe" if WIN else "mongod")
BUILD = FRONTEND / "build"
PORT, MONGO_PORT = 8001, 27017
URL = f"http://localhost:{PORT}"
CMD = ".\\agentos" if WIN else "./agentos"  # how to type the command in this folder (PowerShell needs the .\)
DOCKER_MONGO = "agentos-mongo"
PIP_INDEX = "https://d33sy5i8bnduwe.cloudfront.net/simple/"  # hosts the optional emergentintegrations package
MONGO_FEED = "https://downloads.mongodb.org/current.json"
MONGO_SERIES = ("8.0", "7.0")  # long-term-support lines tried first; the newest release is the fallback
AGENTS = {"Claude Code": ("claude", "npm install -g @anthropic-ai/claude-code"), "Codex": ("codex", "npm install -g @openai/codex"),
          "GitHub Copilot CLI": ("copilot", "npm install -g @github/copilot"), "Google Antigravity": ("agy", "see antigravity.google" if WIN else "curl -fsSL https://antigravity.google/cli/install.sh | bash"),
          "Cursor": ("cursor-agent", "see cursor.com/cli")}
BACKEND_ENV = f'MONGO_URL="mongodb://localhost:{MONGO_PORT}"\nDB_NAME="agentos"\nCORS_ORIGINS="*"\n'
YES = False  # --yes: accept every default without asking
# remote access (agentos remote on): the password file switches the login on; remote.json only drives HTTPS (Caddy/Tailscale)
REMOTE_FILE, AUTH_FILE, CADDY_HOME = HOME / "remote.json", HOME / "auth.json", HOME / "caddy"
CADDY_RELEASES = "https://api.github.com/repos/caddyserver/caddy/releases/latest"


# ---------- small helpers ----------
def say(text=""):
    try:
        print(text, flush=True)  # a no-op when started by pythonw (no console)
    except (OSError, ValueError):  # output closed (a pipe that went away): keep working, the log has the details
        pass


def step(text):
    say(f"\n== {text}")


def notify(text):
    """Shows a message even when there is no terminal (started from a shortcut or at login)."""
    say(text)
    if sys.stdout is None and WIN:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "AgentOS", 0x40)
    elif not sys.stdout or not sys.stdout.isatty():
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "AgentOS", text], capture_output=True)


def fail(text):
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / "agentos.log", "a", encoding="utf-8") as fh:
        fh.write(f"{time.ctime()}  {text}\n")
    notify(f"Stopped: {text}")
    sys.exit(1)


def ask(question, default=True):
    if YES or not sys.stdin or not sys.stdin.isatty():
        return default
    try:
        answer = input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    return default if not answer else answer in ("y", "yes")


def run(cmd, cwd=None, quiet=False, env=None):
    """Runs a command and returns True when it succeeded. Programs are looked up first: on Windows many are .cmd files."""
    exe = shutil.which(cmd[0]) or cmd[0]
    try:
        p = subprocess.run([exe] + list(cmd[1:]), cwd=cwd, capture_output=quiet, text=True, env=env)
    except OSError:
        return False
    return p.returncode == 0


def listening(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_for(check, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(1)
    return False


def api_up():
    try:
        with urllib.request.urlopen(f"{URL}/api/", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def node_major():
    try:
        out = subprocess.run([shutil.which("node") or "node", "--version"], capture_output=True, text=True).stdout
        return int(out.strip().lstrip("v").split(".")[0])
    except (OSError, ValueError):
        return 0


def refresh_path():
    """Windows: re-read PATH from the registry, so programs installed after this window opened are found."""
    if not WIN:
        return
    import winreg
    parts = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                parts += os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]).split(";")
        except OSError:
            pass
    seen, merged = set(), []
    for p in parts + os.environ.get("PATH", "").split(";"):
        if p and p.lower() not in seen:
            seen.add(p.lower())
            merged.append(p)
    os.environ["PATH"] = ";".join(merged)


def files_hash(paths):
    """A fingerprint of files (and folders, recursively), used to skip work that is already done."""
    h = hashlib.sha1()
    for p in paths:
        for f in sorted(p.rglob("*") if p.is_dir() else [p]):
            if f.is_file():
                h.update(str(f.relative_to(p.parent)).replace("\\", "/").encode())
                h.update(f.read_bytes().replace(b"\r\n", b"\n"))  # git may rewrite line endings on checkout
    return h.hexdigest()


def yarn():
    """How to run Yarn 1 (the dashboard pins yarn@1.22.22): corepack where Node still ships it, else npx."""
    return ["corepack", "yarn"] if shutil.which("corepack") else ["npx", "--yes", "yarn@1.22.22"]


def read_text(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# ---------- processes we start in the background ----------
def detached(cmd, log, cwd=None, env=None):
    LOGS.mkdir(parents=True, exist_ok=True)
    out = open(LOGS / log, "a", encoding="utf-8")
    flags = (0x00000008 | 0x00000200) if WIN else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                            creationflags=flags, start_new_session=not WIN, close_fds=True)


def remember(name, proc):
    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / f"{name}.pid").write_text(str(proc.pid))


def ours(pid, word):
    """True when process `pid` is still the program we started (process ids are reused)."""
    try:
        if WIN:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout.lower()
            return word in out
        return word in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="ignore").lower()
    except OSError:
        return False


def kill(name, word):
    pidfile = RUN / f"{name}.pid"
    try:
        pid = int(read_text(pidfile))
    except ValueError:
        return False
    pidfile.unlink(missing_ok=True)
    if not ours(pid, word):
        return False
    if WIN:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        import signal
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                return False
    return True


# ---------- MongoDB ----------
def os_release():
    info = {}
    for line in read_text(Path("/etc/os-release")).splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k] = v.strip().strip('"')
    return info


UBUNTU_CODENAMES = {"focal": "20.04", "jammy": "22.04", "noble": "24.04", "plucky": "25.04", "questing": "25.10"}


def mongo_targets(system, osr):
    """MongoDB build names to try for this machine, best first."""
    if system == "Windows":
        return ["windows"]
    ids = [osr.get("ID", "")] + osr.get("ID_LIKE", "").split()
    version = osr.get("VERSION_ID", "")
    if "ubuntu" in ids:  # derivatives (Mint, Pop!_OS...) carry the Ubuntu release they are built on
        v = version if osr.get("ID") == "ubuntu" else UBUNTU_CODENAMES.get(osr.get("UBUNTU_CODENAME", ""), version)
        try:
            n = int(v.replace(".", "")[:4])
        except ValueError:
            n = 2404
        return [f"ubuntu{x}" for x in (2604, 2404, 2204, 2004) if x <= n]
    if "debian" in ids:
        try:
            n = int(version.split(".")[0]) if osr.get("ID") == "debian" else 12
        except ValueError:
            n = 12
        return [f"debian{x}" for x in (13, 12, 11) if x <= n]
    if osr.get("ID") == "amzn":
        return ["amazon2023"] if version.startswith("2023") else ["amazon2"]
    if {"rhel", "centos", "fedora"} & set(ids) or osr.get("ID") in ("rocky", "almalinux", "ol"):
        if osr.get("ID") == "fedora":
            return ["rhel93", "rhel90", "rhel10"]  # best effort: MongoDB does not build for Fedora
        major = version.split(".")[0]
        return {"8": ["rhel8", "rhel80"], "9": ["rhel93", "rhel90"], "10": ["rhel10"]}.get(major, [])
    if "suse" in " ".join(ids) or "sles" in ids:
        return ["suse16"] if version.startswith("16") else ["suse15"]
    return []  # Arch and others: no official build


def pick_mongo(feed, system, machine, osr):
    """The download to use from MongoDB's release feed: {'version', 'url', 'sha256', 'target'}, or None."""
    arch = "aarch64" if machine.lower() in ("arm64", "aarch64") else "x86_64"
    targets = mongo_targets(system, osr)
    releases = [v for v in feed.get("versions", []) if v.get("production_release")]
    ordered = [v for s in MONGO_SERIES for v in releases if v["version"].startswith(s + ".")] + releases
    for target in targets:  # a build for this exact release first (its libraries match), the long-term line within it
        for v in ordered:
            for d in v.get("downloads", []):
                if d.get("target") == target and d.get("arch") == arch and d.get("edition") in ("targeted", "base"):
                    return {"version": v["version"], "url": d["archive"]["url"], "sha256": d["archive"].get("sha256"), "target": target}
    return None


class RangeFile(io.RawIOBase):
    """A remote file read with HTTP range requests: lets zipfile pull one program out of an 800 MB archive."""

    def __init__(self, url):
        self.url, self.pos = url, 0
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as r:
            self.size = int(r.headers["Content-Length"])

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        return self.pos

    def readinto(self, b):
        n = min(len(b), self.size - self.pos)
        if n <= 0:
            return 0
        req = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{self.pos + n - 1}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
        b[:len(data)] = data
        self.pos += len(data)
        return len(data)


def download(url, dest):
    with urllib.request.urlopen(url, timeout=120) as r, open(dest, "wb") as out:
        total, done, last = int(r.headers.get("Content-Length") or 0), 0, 0
        while chunk := r.read(1 << 20):
            out.write(chunk)
            done += len(chunk)
            if total and done - last > total / 10:
                last = done
                say(f"   {done * 100 // total}%")


def mongod_works():
    try:
        return subprocess.run([str(MONGOD), "--version"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def install_mongod():
    """Downloads the official MongoDB server program into ~/.agentos/mongodb. Returns False when it is not possible here."""
    try:
        with urllib.request.urlopen(MONGO_FEED, timeout=60) as r:
            feed = json.load(r)
    except (OSError, ValueError) as e:
        say(f"   Could not read MongoDB's release list: {e}")
        return False
    pick = pick_mongo(feed, platform.system(), platform.machine(), {} if WIN else os_release())
    if not pick:
        say("   MongoDB publishes no build for this system.")
        return False
    MONGOD.parent.mkdir(parents=True, exist_ok=True)
    say(f"   Downloading MongoDB {pick['version']} ({pick['target']})...")
    try:
        if WIN:  # take only mongod.exe (30 MB) out of the 800 MB zip; zip's CRC check verifies it
            z = zipfile.ZipFile(io.BufferedReader(RangeFile(pick["url"]), buffer_size=1 << 20))
            for name in ("bin/mongod.exe", "bin/vc_redist.x64.exe"):
                member = next((i for i in z.infolist() if i.filename.endswith(name)), None)
                if member is None and name.endswith("mongod.exe"):
                    raise StopIteration  # no server program in this archive
                if member and (name.endswith("mongod.exe") or not mongod_works()):  # the runtime only when mongod needs it
                    (MONGO_HOME / "bin" / Path(name).name).write_bytes(z.read(member))
        else:
            with tempfile.TemporaryDirectory() as tmp:
                archive = Path(tmp) / "mongodb.tgz"
                download(pick["url"], archive)
                if pick["sha256"] and hashlib.sha256(archive.read_bytes()).hexdigest() != pick["sha256"]:
                    say("   The download is damaged (checksum mismatch).")
                    return False
                with tarfile.open(archive) as t:
                    member = next(m for m in t.getmembers() if m.name.endswith("/bin/mongod"))
                    MONGOD.write_bytes(t.extractfile(member).read())
                MONGOD.chmod(0o755)
    except (OSError, StopIteration, zipfile.BadZipFile, tarfile.TarError) as e:
        say(f"   Download failed: {e}")
        return False
    if WIN and not mongod_works() and (MONGO_HOME / "bin" / "vc_redist.x64.exe").exists():
        say("   Installing the Microsoft Visual C++ runtime MongoDB needs (Windows may ask for permission)...")
        run([str(MONGO_HOME / "bin" / "vc_redist.x64.exe"), "/install", "/passive", "/norestart"])
    if not mongod_works():
        say(f"   {MONGOD} does not run on this system.")
        return False
    say("   Ready.")
    return True


def docker_mongo():
    if not shutil.which("docker"):
        fail("--docker was given but Docker is not installed.")
    if not run(["docker", "info"], quiet=True):
        fail("Docker is installed but not running. Start Docker Desktop, wait until it is ready, and try again.")
    if not run(["docker", "start", DOCKER_MONGO], quiet=True):
        say("   Creating the database container (first time only)...")
        if not run(["docker", "run", "-d", "--name", DOCKER_MONGO, "-p", f"{MONGO_PORT}:27017", "-v", f"{DOCKER_MONGO}-data:/data/db", "mongo:7"]):
            fail("Docker could not start MongoDB. The message above says why.")


def ensure_mongo(docker=False, start=True):
    """Uses a running MongoDB, else the bundled one (downloaded on first use), else Docker when asked."""
    if listening(MONGO_PORT):
        return "running"
    if docker:
        docker_mongo()
    else:
        if not MONGOD.exists() and shutil.which("docker"):  # switching from the older Docker setup: the data stays in the container
            say("   Note: if you used AgentOS before with Docker, your data is in the 'agentos-mongo' container. To keep it,\n"
                "   start Docker Desktop and use --docker (for example: agentos start --docker). Otherwise a new, empty database is used.")
        if not MONGOD.exists() and not install_mongod():
            hint = "start MongoDB yourself on port 27017, install Docker and run with --docker, or use your distribution's MongoDB package"
            fail(f"MongoDB could not be set up automatically: {hint}.")
        if not start:
            return "installed"
        (MONGO_HOME / "data").mkdir(parents=True, exist_ok=True)
        proc = detached([str(MONGOD), "--dbpath", str(MONGO_HOME / "data"), "--port", str(MONGO_PORT), "--bind_ip", "127.0.0.1"], "mongod.log")
        remember("mongod", proc)
    if not wait_for(lambda: listening(MONGO_PORT), 60):
        fail(f"MongoDB did not start. See {LOGS / 'mongod.log'}")
    return "started"


# ---------- remote access: names and settings ----------
def auth_module():
    """backend/auth.py: standard library only, so the system Python can use it to write the password file."""
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    import auth
    return auth


def backend_env(dev=False):
    """The backend finds the password and remote settings through AGENTOS_HOME, like this installer does.
    In --dev mode it also learns the dev server's address: the only other page allowed to open an agent sign-in."""
    env = {**os.environ, "AGENTOS_HOME": str(HOME)}
    env.pop("AGENTOS_DEV_ORIGIN", None)
    if dev:
        env["AGENTOS_DEV_ORIGIN"] = "http://localhost:3000"
    return env


def read_remote():
    try:
        data = json.loads(REMOTE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("mode") in ("domain", "tailscale", "proxy") else {"mode": "off"}
    except (OSError, ValueError):
        return {"mode": "off"}


def write_remote(mode, host=""):
    HOME.mkdir(parents=True, exist_ok=True)
    REMOTE_FILE.write_text(json.dumps({"mode": mode, "host": host} if host else {"mode": mode}), encoding="utf-8")


def sslip_name(ip):
    """A free DNS name for a bare IP address (sslip.io answers with the IP written in the name), so HTTPS works without a domain."""
    import ipaddress
    addr = ipaddress.ip_address(ip.strip())
    return f"{addr.compressed.replace('.', '-').replace(':', '-')}.sslip.io"


def remote_target(value):
    """What the owner typed -> (mode, host)."""
    import ipaddress
    import re
    v = (value or "").strip().lower()
    if v in ("tailscale", "proxy"):
        return v, ""
    try:
        ipaddress.ip_address(v)
        return "domain", sslip_name(v)
    except ValueError:
        pass
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if not re.fullmatch(rf"{label}(?:\.{label})+", v):
        raise ValueError(f"'{value}' is not a domain name or an IP address (type it without https:// or a path)")
    return "domain", v


def caddyfile(host):
    return f"{host} {{\n\treverse_proxy 127.0.0.1:{PORT}\n}}\n"


def pick_caddy(release, system, machine):
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine.lower())
    ext = {"Linux": "linux_{}.tar.gz", "Windows": "windows_{}.zip"}.get(system)
    if not arch or not ext:
        return None
    version = release["tag_name"].lstrip("v")
    assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    name, sums = f"caddy_{version}_{ext.format(arch)}", f"caddy_{version}_checksums.txt"
    if name not in assets or sums not in assets:
        return None
    return {"version": version, "name": name, "url": assets[name], "checksums_url": assets[sums]}


def password_from_env_or_stdin():
    if os.environ.get("AGENTOS_PASSWORD"):
        return os.environ["AGENTOS_PASSWORD"]
    if not sys.stdin.isatty():
        line = sys.stdin.readline().rstrip("\r\n")
        return line or None
    return None


def set_password(interactive):
    """Sets the owner's password (asked twice in a terminal; else from AGENTOS_PASSWORD or standard input)."""
    auth = auth_module()
    for _ in range(3 if interactive else 1):
        if interactive:
            import getpass
            pw = getpass.getpass(f"   Choose a password for AgentOS (at least {auth.MIN_PASSWORD} characters): ")
            if pw != getpass.getpass("   Type it again: "):
                say("   The two passwords differ.")
                continue
        else:
            pw = password_from_env_or_stdin()
            if pw is None:
                say("   No password given: set AGENTOS_PASSWORD, pipe it in, or run this in a terminal.")
                return False
        if len(pw) < auth.MIN_PASSWORD:
            say(f"   Too short: use at least {auth.MIN_PASSWORD} characters.")
            continue
        auth.write_auth(HOME, pw)
        return True
    return False


# ---------- remote access: HTTPS in front of AgentOS ----------
CADDY = CADDY_HOME / ("caddy.exe" if WIN else "caddy")


def sha512_ok(path, checksums, name):
    want = None
    for line in checksums.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name:
            want = parts[0].lower()
    if not want:
        return False
    h = hashlib.sha512()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest() == want


def install_caddy():
    """Downloads Caddy (a single program that gets free HTTPS certificates and renews them) into ~/.agentos/caddy."""
    try:
        req = urllib.request.Request(CADDY_RELEASES, headers={"Accept": "application/vnd.github+json", "User-Agent": "agentos-installer"})
        with urllib.request.urlopen(req, timeout=30) as r:
            pick = pick_caddy(json.load(r), platform.system(), platform.machine())
        if not pick:
            say("   Caddy has no build for this computer.")
            return False
        with urllib.request.urlopen(pick["checksums_url"], timeout=30) as r:
            sums = r.read().decode("utf-8", "replace")
        say(f"   Downloading Caddy {pick['version']}...")
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / pick["name"]
            download(pick["url"], archive)
            if not sha512_ok(archive, sums, pick["name"]):
                say("   The Caddy download did not match its published checksum, so it was not installed.")
                return False
            CADDY_HOME.mkdir(parents=True, exist_ok=True)
            if pick["name"].endswith(".zip"):
                with zipfile.ZipFile(archive) as z, z.open("caddy.exe") as src, open(CADDY, "wb") as out:
                    shutil.copyfileobj(src, out)
            else:
                with tarfile.open(archive) as t:
                    src = t.extractfile("caddy")
                    with open(CADDY, "wb") as out:
                        shutil.copyfileobj(src, out)
                CADDY.chmod(0o755)
        return True
    except (OSError, ValueError, KeyError, tarfile.TarError, zipfile.BadZipFile) as e:
        say(f"   Could not download Caddy: {e}")
        return False


def caddy_env():
    # certificates and Caddy's own settings stay inside ~/.agentos/caddy
    return {**os.environ, "XDG_DATA_HOME": str(CADDY_HOME / "data"), "XDG_CONFIG_HOME": str(CADDY_HOME / "config")}


def ensure_caddy():
    """Starts Caddy in front of AgentOS for the domain in remote.json (or reloads it when it already runs). A failure is a
    warning: AgentOS itself still starts, for this machine and for connectors."""
    if not CADDY.exists() and not install_caddy():
        say("   Warning: Caddy could not be installed, so HTTPS for other devices is not available. Run: agentos remote off")
        return "failed"
    conf = CADDY_HOME / "Caddyfile"
    conf.write_text(caddyfile(read_remote().get("host", "")), encoding="utf-8")
    pid = read_text(RUN / "caddy.pid")
    if pid.isdigit() and ours(int(pid), "caddy"):
        run([str(CADDY), "reload", "--config", str(conf), "--adapter", "caddyfile"], quiet=True, env=caddy_env())
        return "running"
    proc = detached([str(CADDY), "run", "--config", str(conf), "--adapter", "caddyfile"], "caddy.log", env=caddy_env())
    remember("caddy", proc)
    wait_for(lambda: listening(443) or proc.poll() is not None, 30)
    time.sleep(2)  # another program may already hold port 443: Caddy then exits right away
    if proc.poll() is not None or not listening(443):
        (RUN / "caddy.pid").unlink(missing_ok=True)
        say(f"   Warning: Caddy (HTTPS) did not start, so other devices cannot reach AgentOS. See {LOGS / 'caddy.log'}:"
            " ports 80 and 443 must be free and allowed.")
        return "failed"
    return "started"


def remote_url():
    r = read_remote()
    if r["mode"] == "domain" and r.get("host"):
        return f"https://{r['host']}"
    if r["mode"] == "tailscale":
        try:
            out = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=15)
            name = json.loads(out.stdout)["Self"]["DNSName"].rstrip(".")
            return f"https://{name}" if name else None
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return None
    return None


def privileged(cmd, why, interactive):
    """Runs a command that needs root: asked first in a terminal; unattended only when sudo needs no password."""
    sudo = [] if WIN or os.geteuid() == 0 else ["sudo"]
    shown = " ".join(sudo + cmd)
    if interactive:
        if not ask(f"{why}. Run '{shown}'?", True):
            say(f"   Skipped. Run it yourself later: {shown}")
            return False
        return run(sudo + cmd)
    if sudo and not run(["sudo", "-n", "true"], quiet=True):
        say(f"   Run this yourself (it needs sudo): {shown}")
        return False
    return run(sudo + cmd, quiet=True)


def remote_on(target, interactive):
    step("Remote access")
    if not target:
        if not interactive:
            fail("Say where AgentOS will be reached, for example: --remote agents.example.com (or an IP, tailscale, proxy)")
        target = input("   Your domain or this server's public IP (or 'tailscale', or 'proxy' if you have your own nginx/Cloudflare): ")
    try:
        mode, host = remote_target(target)
    except ValueError as e:
        fail(str(e))
    if mode == "domain" and not host.endswith(".sslip.io"):
        try:
            addrs = sorted({i[4][0] for i in socket.getaddrinfo(host, 443)})
            say(f"   {host} points to {', '.join(addrs)}. Make sure that is this server.")
        except socket.gaierror:
            say(f"   {host} does not resolve yet. Point it at this server's IP (a DNS A record), or no certificate can be issued.")
            if interactive and not ask("Continue anyway?", False):
                fail("Remote access was not turned on.")
    if not AUTH_FILE.exists():
        say("   Other devices will need a password to open AgentOS.")
        if not set_password(interactive):
            fail("No password, so remote access stays off.")
    if mode == "domain":
        if not CADDY.exists() and not install_caddy():
            fail("Caddy could not be installed, so HTTPS cannot be set up. Use 'proxy' with your own web server instead.")
        if not WIN:
            privileged(["setcap", "cap_net_bind_service=+ep", str(CADDY)], "Caddy needs permission to use ports 80 and 443", interactive)
            if shutil.which("ufw"):
                privileged(["ufw", "allow", "80,443/tcp"], "Allow ports 80 and 443 in this server's firewall (ufw)", interactive)
        say("   Also allow ports 80 and 443 in your VPS provider's firewall, if it has one.")
    elif mode == "tailscale":
        if not shutil.which("tailscale") or not run(["tailscale", "status"], quiet=True):
            fail("Tailscale is not installed or not connected here. Install it (https://tailscale.com/download), run 'tailscale up', then try again.")
        out = subprocess.run(["tailscale", "serve", "--bg", str(PORT)], capture_output=True, text=True)
        if out.returncode != 0 and not (not WIN and privileged(["tailscale", "serve", "--bg", str(PORT)], "tailscale serve needs permission", interactive)):
            say((out.stdout + out.stderr).strip())
            fail("tailscale serve did not start. If the message mentions HTTPS, enable it with the link above, then try again.")
    else:
        say(f"   Point your proxy at http://127.0.0.1:{PORT}. Serve it over HTTPS: browsers send the sign-in cookie only over HTTPS.")
    write_remote(mode, host)
    step("Start after a reboot")
    autostart(True)
    if WIN:
        say("   On Windows, AgentOS starts when you log in. On a dedicated server, turn on automatic sign-in so it starts after a reboot.")
    else:
        import getpass
        privileged(["loginctl", "enable-linger", getpass.getuser()], "So AgentOS starts after a reboot without anyone logging in", interactive)
    if mode == "domain" and api_up():
        ensure_caddy()
    url = remote_url()
    say(f"\nOpen {url} and sign in with your password." if url else "\nRemote access is on: sign in with your password at the address your proxy serves.")
    if mode == "domain":
        say("   The first visit can take a minute while the certificate is issued.")


def tailscale_serving():
    """True while `tailscale serve` still forwards to AgentOS."""
    try:
        out = subprocess.run(["tailscale", "serve", "status"], capture_output=True, text=True, timeout=15)
        return f"127.0.0.1:{PORT}" in out.stdout or f"localhost:{PORT}" in out.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def remote_off():
    step("Remote access")
    mode = read_remote()["mode"]
    kill("caddy", "caddy")
    if mode == "tailscale" and not run(["tailscale", "serve", "--https=443", "off"], quiet=True) and not WIN:
        privileged(["tailscale", "serve", "--https=443", "off"], "tailscale serve needs permission to stop", sys.stdin.isatty() and not YES)
    write_remote("off")
    # the password goes only once nothing outside can reach AgentOS any more
    still_open = (mode == "domain" and listening(443) and (RUN / "caddy.pid").exists()) or (mode == "tailscale" and tailscale_serving())
    if still_open:
        say("   AgentOS can still be reached from other devices, so the password was kept. Stop that first, then run this again.")
    elif AUTH_FILE.exists() and ask("Also remove the password? AgentOS will then only be reachable from this computer", True):
        AUTH_FILE.unlink()
        say("   Password removed.")
    say("   Remote access is off." if not still_open else "   Remote access is switched off in AgentOS's settings.")


# ---------- installation ----------
def check(quiet=False):
    """What is on this machine. Returns the list of things that block installation."""
    if not quiet:
        step("Checking this computer")
    missing = []
    if sys.version_info < (3, 11):
        missing.append("Python 3.11 or newer (https://www.python.org/downloads/)")
    needs_node = not dashboard_current()
    major = node_major()
    if needs_node and (major < 18 or not (shutil.which("corepack") or shutil.which("npx"))):
        missing.append("Node.js 18 or newer, to build the dashboard (https://nodejs.org)")
    mongo = ("already running" if listening(MONGO_PORT) else "bundled copy ready" if MONGOD.exists()
             else "will be downloaded" if WIN or mongo_targets(platform.system(), os_release()) else "no automatic download for this system")
    found = [name for name, (exe, _) in AGENTS.items() if shutil.which(exe)]
    if not quiet:
        say(f"   Python {sys.version.split()[0]:<10} {'ok' if sys.version_info >= (3, 11) else 'too old'}")
        say(f"   Node.js {('v' + str(major)) if major else 'not found':<10} {'ok' if major >= 18 else 'needed' if needs_node else 'not needed (dashboard already built)'}")
        say(f"   MongoDB      {mongo}")
        say(f"   Coding agents found: {', '.join(found) or 'none'}")
        if not found:
            say("   Your CEO needs one coding agent, installed and signed in. For example:")
            for name, (_, how) in AGENTS.items():
                say(f"     {name:<20} {how}")
    return missing


def backend_deps(with_emergent):
    step("Backend (Python packages; the first time takes a few minutes)")
    if not VENV_PY.exists() and not run([sys.executable, "-m", "venv", str(BACKEND / ".venv")]):
        fail("Could not create the Python environment in backend/.venv")
    reqs = [BACKEND / "requirements-local.txt"] + ([BACKEND / "requirements-emergent.txt"] if with_emergent else [])
    stamp, want = BACKEND / ".venv" / ".agentos-requirements", files_hash(reqs)
    if read_text(stamp) == want:
        say("   Already up to date.")
        return
    run([str(VENV_PY), "-m", "pip", "install", "-q", "--upgrade", "pip"], quiet=True)
    for req in reqs:
        extra = ["--extra-index-url", PIP_INDEX] if req.name == "requirements-emergent.txt" else []
        cmd = [str(VENV_PY), "-m", "pip", "install", "-q", "-r", req.name] + extra
        ok = run(cmd, cwd=BACKEND)
        if not ok:
            say("   Retrying once (a download may have dropped)...")
            ok = run(cmd, cwd=BACKEND)
        if not ok:
            fail(f"Installing {req.name} failed. The message above says why (often: no internet connection).")
    stamp.write_text(want)
    say("   Ready.")


def dashboard_hash():
    return files_hash([FRONTEND / "src", FRONTEND / "public", FRONTEND / "package.json", FRONTEND / "yarn.lock",
                       FRONTEND / "craco.config.js", FRONTEND / "tailwind.config.js"])


def dashboard_current():
    return (BUILD / "index.html").exists() and read_text(BUILD / ".agentos-build") == dashboard_hash()


def node_packages():
    stamp, want = FRONTEND / "node_modules" / ".agentos-lock", files_hash([FRONTEND / "yarn.lock", FRONTEND / "package.json"])
    if read_text(stamp) == want:
        return
    say("   Installing dashboard packages...")
    if not run(yarn() + ["install", "--frozen-lockfile", "--silent"], cwd=FRONTEND):
        fail("Installing the dashboard packages failed. The message above says why.")
    stamp.write_text(want)


def build_dashboard():
    step("Dashboard (built once; the first time takes a few minutes)")
    if dashboard_current():
        say("   Already up to date.")
        return
    node_packages()
    say("   Building...")
    env = {**os.environ, "REACT_APP_SAME_ORIGIN": "true", "GENERATE_SOURCEMAP": "false", "CI": "false"}
    if not run(yarn() + ["build"], cwd=FRONTEND, quiet=True, env=env):
        run(yarn() + ["build"], cwd=FRONTEND, env=env)  # show the error
        fail("Building the dashboard failed. The message above says why.")
    (BUILD / ".agentos-build").write_text(dashboard_hash())
    say("   Ready.")


def env_file():
    path = BACKEND / ".env"
    if path.exists():
        say("   Kept your existing backend/.env")
    else:
        path.write_text(BACKEND_ENV, encoding="utf-8")
        say("   Created backend/.env")


def wants_emergent(flag):
    return flag or "EMERGENT_LLM_KEY=" in read_text(BACKEND / ".env").replace(" ", "")


# ---------- shortcuts and start on login ----------
def launcher():
    """(program, arguments) that start AgentOS without a terminal window."""
    py = Path(sys.executable)
    if WIN and (py.parent / "pythonw.exe").exists():
        py = py.parent / "pythonw.exe"
    return str(py), f'"{ROOT / "install.py"}" start --background'


def win_shortcut(folder_expr, name, extra_args=""):
    program, args = launcher()
    icon = FRONTEND / "public" / "favicon.ico"
    ps = (f"$d = {folder_expr}; $s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d '{name}.lnk')); "
          f"$s.TargetPath = '{program}'; $s.Arguments = '{args}{extra_args}'; $s.WorkingDirectory = '{ROOT}'; "
          + (f"$s.IconLocation = '{icon}'; " if icon.exists() else "") + "$s.Save()")
    return run(["powershell", "-NoProfile", "-Command", ps], quiet=True)


def desktop_entry(extra=""):
    program, args = launcher()
    icon = next((p for p in (FRONTEND / "public" / "logo192.png", FRONTEND / "public" / "favicon.ico") if p.exists()), None)
    return ("[Desktop Entry]\nType=Application\nName=AgentOS\nComment=Your AI software company\n"
            f"Exec={program} {args}{extra}\nTerminal=false\nCategories=Development;\n" + (f"Icon={icon}\n" if icon else ""))


def shortcuts():
    if WIN:
        ok = win_shortcut("[Environment]::GetFolderPath('Programs')", "AgentOS")
        ok = win_shortcut("[Environment]::GetFolderPath('Desktop')", "AgentOS") and ok
        say("   Added AgentOS to the Start menu and the desktop." if ok else "   Could not create the shortcuts.")
        return
    apps = Path.home() / ".local/share/applications"
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "agentos.desktop").write_text(desktop_entry(), encoding="utf-8")
    desktop = Path(subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True).stdout.strip() or Path.home() / "Desktop") \
        if shutil.which("xdg-user-dir") else Path.home() / "Desktop"
    if desktop.is_dir():
        target = desktop / "agentos.desktop"
        shutil.copy(apps / "agentos.desktop", target)
        target.chmod(0o755)
        run(["gio", "set", str(target), "metadata::trusted", "true"], quiet=True)
    say("   Added AgentOS to your applications menu" + (" and desktop." if desktop.is_dir() else "."))


SYSTEMD_UNIT = Path.home() / ".config/systemd/user/agentos.service"
XDG_AUTOSTART = Path.home() / ".config/autostart/agentos.desktop"


def startup_folder():
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Startup')"], capture_output=True, text=True)
    return Path(out.stdout.strip())


def autostart(on):
    if WIN:
        if on:
            ok = win_shortcut("[Environment]::GetFolderPath('Startup')", "AgentOS", " --no-browser")
            say("   AgentOS will start when you log in." if ok else "   Could not set up start on login.")
        else:
            (startup_folder() / "AgentOS.lnk").unlink(missing_ok=True)
            say("   AgentOS will no longer start when you log in.")
        return
    systemd = shutil.which("systemctl") and run(["systemctl", "--user", "show-environment"], quiet=True)
    if on and systemd:
        program, args = launcher()
        SYSTEMD_UNIT.parent.mkdir(parents=True, exist_ok=True)
        # the coding agents live on this user's PATH (~/.local/bin, npm global): give the service the same PATH
        SYSTEMD_UNIT.write_text("[Unit]\nDescription=AgentOS\nAfter=network-online.target\n\n[Service]\nType=oneshot\nRemainAfterExit=yes\n"
                                f"Environment=PATH={os.environ.get('PATH', '')}\nEnvironment=AGENTOS_HOME={HOME}\nExecStart={program} {args} --no-browser\n"
                                f"ExecStop={program} \"{ROOT / 'install.py'}\" stop\n\n[Install]\nWantedBy=default.target\n", encoding="utf-8")
        run(["systemctl", "--user", "daemon-reload"], quiet=True)
        ok = run(["systemctl", "--user", "enable", "agentos.service"], quiet=True)
        say("   AgentOS will start when you log in (systemd user service)." if ok else "   Could not enable the systemd user service.")
    elif on:
        XDG_AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        XDG_AUTOSTART.write_text(desktop_entry(" --no-browser"), encoding="utf-8")
        say("   AgentOS will start when you log in to your desktop.")
    else:
        if SYSTEMD_UNIT.exists():
            run(["systemctl", "--user", "disable", "agentos.service"], quiet=True)
            SYSTEMD_UNIT.unlink()
        XDG_AUTOSTART.unlink(missing_ok=True)
        say("   AgentOS will no longer start when you log in.")


def autostart_enabled():
    if WIN:
        try:
            return (startup_folder() / "AgentOS.lnk").exists()
        except OSError:
            return False
    return SYSTEMD_UNIT.exists() or XDG_AUTOSTART.exists()


def offer_signin(interactive):
    """Agents that say they are signed out: sign them in here (attached to this terminal), or point to the dashboard.
    Returns the labels still not signed in."""
    step("Coding agent sign-in")
    try:
        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))
        import catalog
        import cli
        import signin
    except Exception:
        say("   Skipped: the sign-in check could not load. Sign in from the dashboard: Usage > Agent accounts.")
        return []
    left = []
    for vendor in cli.VENDORS_CLI:
        if not cli._which(vendor) or signin.status(vendor) != "signed_out":
            continue
        label = catalog.VENDORS[vendor]["label"]
        argv, env = signin.command(vendor)
        if interactive and ask(f"Sign in to {label} now?", True):
            try:
                subprocess.run(argv, env={**os.environ, **env})
            except KeyboardInterrupt:  # Ctrl+C cancels the sign-in; the console sends it to us too
                say("")
            if signin.status(vendor) != "signed_out":
                continue
        left.append(label)
    if left:
        say("   Not signed in: " + ", ".join(left) + ". Sign in from the dashboard: Usage > Agent accounts.")
    else:
        say("   Every agent that can report it is signed in.")
    return left


# ---------- commands ----------
def cmd_install(a):
    missing = check()
    if missing:
        fail("install these first, then run this again:\n" + "\n".join(f" - {m}" for m in missing)
             + "\nThe one-line installer in guide.md installs them for you.")
    offer_signin(sys.stdin.isatty() and not YES)
    step("Settings")
    if a.no_env:
        say("   Skipped (--no-env): create backend/.env as described in guide.md.")
    else:
        env_file()
    backend_deps(wants_emergent(a.with_emergent))
    build_dashboard()
    step("Database")
    say(f"   MongoDB: {ensure_mongo(a.docker, start=False)}")
    if a.remote or ask("Will you open AgentOS from other devices (a VPS, your phone)?", False):
        remote_on(a.remote, interactive=sys.stdin.isatty() and not YES)
    step("Shortcuts")
    if ask("Add AgentOS to the Start menu / applications menu and the desktop?", True):
        shortcuts()
    if ask("Start AgentOS automatically when you log in?", False):
        autostart(True)
    say("\nSetup is complete.")
    if ask("Start AgentOS now?", True):
        a.background = True
        cmd_start(a)
    else:
        say(f"\nStart it later with the AgentOS shortcut, or:  {CMD} start")


def backend_cmd():
    return [str(VENV_PY), "-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(PORT)]


def cmd_start(a):
    refresh_path()
    if not VENV_PY.exists():
        fail(f"AgentOS is not installed yet. Run:  {CMD} install")
    if not (BACKEND / ".env").exists() and not os.environ.get("MONGO_URL"):
        fail("backend/.env is missing. Run the install again, or create it as described in guide.md.")
    if not a.dev and not (BUILD / "index.html").exists():
        fail("The dashboard has not been built. Run the install again.")
    if api_up():
        if read_remote()["mode"] == "domain":
            ensure_caddy()
        say(f"AgentOS is already running: {URL}")
        if not a.no_browser:
            webbrowser.open(URL)
        return
    if listening(PORT):
        fail(f"Port {PORT} is used by another program. Close it and try again.")
    started_db = ensure_mongo(a.docker) == "started" and not a.docker
    started_caddy = read_remote()["mode"] == "domain" and ensure_caddy() == "started"
    if a.background and not a.dev:
        remember("backend", detached(backend_cmd(), "backend.log", cwd=BACKEND, env=backend_env()))
        if not wait_for(api_up, 90):
            fail(f"The backend did not start. See {LOGS / 'backend.log'}")
        say(f"AgentOS is running at {URL}")
        say(f"Stop it with:  {CMD} stop")
        if not a.no_browser:
            webbrowser.open(URL)
        return
    api = web = None
    try:
        step("Starting")
        api = subprocess.Popen(backend_cmd(), cwd=BACKEND, env=backend_env(a.dev))
        remember("backend", api)
        if not wait_for(lambda: api_up() or api.poll() is not None, 90) or api.poll() is not None:
            fail("The backend did not start. Its message is shown above.")
        target = URL
        if a.dev:  # dashboard development server with live reload, talking to the backend on its own port
            node_packages()
            web = subprocess.Popen([shutil.which(yarn()[0]) or yarn()[0]] + yarn()[1:] + ["start"], cwd=FRONTEND,
                                   env={**os.environ, "REACT_APP_BACKEND_URL": URL, "BROWSER": "none"})
            wait_for(lambda: listening(3000) or web.poll() is not None, 180)
            target = "http://localhost:3000"
        say(f"\nAgentOS is running:  {target}\nKeep this window open. Press Ctrl+C here to stop it.\n")
        if not a.no_browser:
            webbrowser.open(target)
        while api.poll() is None and (web is None or web.poll() is None):
            time.sleep(1)
    except KeyboardInterrupt:
        say("\nStopping...")
    finally:
        for p in (web, api):
            if p and p.poll() is None:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True) if WIN else p.terminate()
        (RUN / "backend.pid").unlink(missing_ok=True)
        if started_db:  # only the database this run started; one that was already running stays up
            kill("mongod", "mongod")
        if started_caddy:
            kill("caddy", "caddy")


def cmd_stop(a):
    stopped = [n for n, w in (("backend", "python"), ("caddy", "caddy"), ("mongod", "mongod")) if kill(n, w)]
    if stopped:
        say(f"Stopped: {', '.join(stopped)}.")
    elif api_up():
        say("AgentOS is running in another window: press Ctrl+C there to stop it.")
    else:
        say("AgentOS is not running.")


def cmd_status(a):
    refresh_path()
    say(f"Dashboard:  {URL + ' (running)' if api_up() else 'not running'}")
    say(f"Database:   {'running' if listening(MONGO_PORT) else 'not running'}"
        + (" (bundled MongoDB)" if MONGOD.exists() else ""))
    say(f"Installed:  {'yes' if VENV_PY.exists() and (BUILD / 'index.html').exists() else 'no'}"
        + ("" if dashboard_current() else "  (dashboard out of date: run update)" if (BUILD / "index.html").exists() else ""))
    say(f"Autostart:  {'on' if autostart_enabled() else 'off'}")
    mode = read_remote()["mode"]
    shown = {"off": "off", "proxy": f"through your own proxy, to http://127.0.0.1:{PORT}"}.get(mode) or f"{remote_url() or 'address unknown'} ({mode})"
    say(f"Remote:     {shown}" + ("  (password set)" if AUTH_FILE.exists() else ""))
    found = [name for name, (exe, _) in AGENTS.items() if shutil.which(exe)]
    say(f"Coding agents: {', '.join(found) or 'none found'}")
    say(f"Logs:       {LOGS}")


def cmd_update(a):
    step("Getting the latest version")
    if (ROOT / ".git").exists() and not run(["git", "rev-parse", "--abbrev-ref", "@{u}"], cwd=ROOT, quiet=True):
        say("   This branch does not follow a remote branch: skipped (use git yourself).")
    elif (ROOT / ".git").exists():
        if not run(["git", "pull", "--ff-only"], cwd=ROOT):
            fail("git pull failed: you may have local changes. Commit or stash them and try again.")
    else:
        say("   Not a git checkout: skipped.")
    was_running = api_up() and (RUN / "backend.pid").exists()
    backend_deps(wants_emergent(a.with_emergent))
    build_dashboard()
    if was_running:
        step("Restarting")
        kill("backend", "python")
        wait_for(lambda: not listening(PORT), 30)
        a.background, a.no_browser = True, True
        cmd_start(a)
    say("\nUp to date.")


def cmd_remote(a):
    if a.value not in ("on", "off"):
        fail("Use:  remote on   or   remote off")
    if a.value == "off":
        remote_off()
    else:
        remote_on(a.remote, interactive=sys.stdin.isatty() and not YES)


def cmd_password(a):
    step("Owner password (protects the dashboard when other devices can open it)")
    if set_password(interactive=sys.stdin.isatty() and not YES):
        say("   Password set. Every browser is signed out and must sign in again.")
    else:
        fail("The password was not changed.")


def cmd_autostart(a):
    if a.value not in ("on", "off"):
        fail("Use:  autostart on   or   autostart off")
    autostart(a.value == "on")


def main():
    global YES
    ap = argparse.ArgumentParser(description="Install and run AgentOS.")
    ap.add_argument("command", nargs="?", default="install", choices=["install", "start", "stop", "status", "update", "autostart", "remote", "password", "check"])
    ap.add_argument("value", nargs="?", help="on or off, for autostart and remote")
    ap.add_argument("--start", action="store_true", help=argparse.SUPPRESS)  # older spelling of `start`
    ap.add_argument("--check", action="store_true", help=argparse.SUPPRESS)  # older spelling of `check`
    ap.add_argument("--background", action="store_true", help="run without a window")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--dev", action="store_true", help="run the dashboard's development server on :3000")
    ap.add_argument("--docker", action="store_true", help="run MongoDB in Docker instead of the bundled copy")
    ap.add_argument("--with-emergent", action="store_true", help="also install the built-in Emergent models")
    ap.add_argument("--no-env", action="store_true", help="do not create backend/.env")
    ap.add_argument("--yes", "-y", action="store_true", help="accept every default without asking")
    ap.add_argument("--remote", metavar="TARGET", help="open AgentOS to other devices: a domain, this server's public IP, tailscale or proxy")
    a = ap.parse_args()
    YES = a.yes
    refresh_path()
    command = "start" if a.start else "check" if a.check else a.command
    if command == "check":
        missing = check()
        say("\nEverything needed is here." if not missing else "\nMissing:\n" + "\n".join(f" - {m}" for m in missing))
        return
    {"install": cmd_install, "start": cmd_start, "stop": cmd_stop, "status": cmd_status, "update": cmd_update, "autostart": cmd_autostart,
     "remote": cmd_remote, "password": cmd_password}[command](a)


if __name__ == "__main__":
    main()
