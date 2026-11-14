#!/usr/bin/env python3
"""One-step setup for Agent Company (AgentOS). Works on Windows, macOS and Linux; needs only Python 3.11+ to start.

    python install.py            set everything up, then ask whether to open the dashboard
    python install.py --start    skip the setup and just start the app
    python install.py --check    only report what is installed; change nothing
    python install.py --no-env   set up, but leave the two .env files to you

Safe to run again: it never overwrites an existing .env file and only installs what is missing.
"""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
WIN = os.name == "nt"
VENV_PY = BACKEND / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
MONGO = "agentos-mongo"
PIP_INDEX = "https://d33sy5i8bnduwe.cloudfront.net/simple/"  # hosts the emergentintegrations package
AGENTS = {"Claude Code": "claude", "Codex": "codex", "GitHub Copilot CLI": "copilot", "Google Antigravity": "agy", "Cursor": "cursor-agent"}
BACKEND_ENV = 'MONGO_URL="mongodb://localhost:27017"\nDB_NAME="agentos"\nCORS_ORIGINS="*"\n'
FRONTEND_ENV = "REACT_APP_BACKEND_URL=http://localhost:8001\n"


def say(text=""):
    print(text, flush=True)


def step(text):
    say(f"\n== {text}")


def stop(text):
    say(f"\nStopped: {text}")
    sys.exit(1)


def run(cmd, cwd=None, quiet=False):
    """Runs a command and returns True when it succeeded. Programs are looked up first: on Windows many are .cmd files."""
    exe = shutil.which(cmd[0]) or cmd[0]
    try:
        p = subprocess.run([exe] + list(cmd[1:]), cwd=cwd, capture_output=quiet, text=True)
    except OSError:
        return False
    return p.returncode == 0


def listening(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_for(check, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(1)
    say(f"   ... still waiting for {what}")
    return False


def node_major():
    try:
        out = subprocess.run([shutil.which("node") or "node", "--version"], capture_output=True, text=True).stdout
        return int(out.strip().lstrip("v").split(".")[0])
    except (OSError, ValueError):
        return 0


def check():
    """Reports what is on this machine. Returns the list of things that block the setup."""
    step("Checking this computer")
    missing = []
    ok = sys.version_info >= (3, 11)
    say(f"   Python {sys.version.split()[0]:<12} {'ok' if ok else 'too old: 3.11 or newer is needed'}")
    if not ok:
        missing.append("Python 3.11 or newer (https://www.python.org/downloads/)")
    major = node_major()
    say(f"   Node.js {('v' + str(major)) if major else 'not found':<11} {'ok' if major >= 18 else 'needed: version 18 or newer'}")
    if major < 18:
        missing.append("Node.js 18 or newer (https://nodejs.org)")
    if not shutil.which("corepack"):
        say("   corepack     not found (it comes with Node.js)")
        missing.append("corepack, which ships with Node.js 18+")
    if listening(27017):
        say("   MongoDB      already running on port 27017")
    elif shutil.which("docker"):
        say("   Docker       found (used to run the MongoDB database)")
    else:
        say("   MongoDB      not running, and Docker was not found")
        missing.append("Docker Desktop (https://www.docker.com/products/docker-desktop/), or MongoDB running on port 27017")
    found = [name for name, exe in AGENTS.items() if shutil.which(exe)]
    say(f"   Coding agents found: {', '.join(found) if found else 'none'}")
    if not found:
        say("   Note: your CEO needs one of: " + ", ".join(AGENTS) + ". Install one and sign in before the first run.")
    return missing


def database():
    step("Database (MongoDB)")
    if listening(27017):
        say("   Already running.")
        return
    if not run(["docker", "info"], quiet=True):
        stop("Docker is installed but not running. Start Docker Desktop, wait until it is ready, and run this script again.")
    if run(["docker", "start", MONGO], quiet=True):
        say(f"   Started the existing '{MONGO}' container.")
    else:
        say("   Creating the database container (first time only, downloads MongoDB)...")
        if not run(["docker", "run", "-d", "--name", MONGO, "-p", "27017:27017", "-v", f"{MONGO}-data:/data/db", "mongo:7"]):
            stop("Docker could not start MongoDB. The message above says why.")
    if not wait_for(lambda: listening(27017), 60, "MongoDB"):
        stop("MongoDB did not start listening on port 27017.")
    say("   Ready.")


def backend():
    step("Backend (Python packages; the first time takes a few minutes)")
    if not VENV_PY.exists():
        if not run([sys.executable, "-m", "venv", str(BACKEND / ".venv")]):
            stop("Could not create the Python environment in backend/.venv")
    run([str(VENV_PY), "-m", "pip", "install", "-q", "--upgrade", "pip"], quiet=True)
    if not run([str(VENV_PY), "-m", "pip", "install", "-q", "-r", "requirements-local.txt", "--extra-index-url", PIP_INDEX], cwd=BACKEND):
        stop("Installing the backend packages failed. The message above says why (often: no internet connection).")
    say("   Ready.")


def frontend():
    step("Dashboard (Node packages; the first time takes a few minutes)")
    if not run(["corepack", "yarn", "install", "--frozen-lockfile", "--silent"], cwd=FRONTEND):
        stop("Installing the dashboard packages failed. The message above says why.")
    say("   Ready.")


def env_files():
    step("Settings files")
    for path, text in ((BACKEND / ".env", BACKEND_ENV), (FRONTEND / ".env", FRONTEND_ENV)):
        if path.exists():
            say(f"   Kept your existing {path.relative_to(ROOT)}")
        else:
            path.write_text(text, encoding="utf-8")
            say(f"   Created {path.relative_to(ROOT)}")


def api_up():
    try:
        with urllib.request.urlopen("http://localhost:8001/api/", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def kill(proc):
    if proc and proc.poll() is None:
        if WIN:  # the dashboard runs as a tree of node processes: stop the whole tree
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.terminate()


def start():
    """Starts the database, the backend and the dashboard, and keeps running until Ctrl+C."""
    if not VENV_PY.exists() or not (FRONTEND / "node_modules").exists():
        stop("The app is not installed yet. Run:  python install.py")
    database()
    for name in ("backend", "frontend"):
        if not (ROOT / name / ".env").exists() and not os.environ.get("MONGO_URL" if name == "backend" else "REACT_APP_BACKEND_URL"):
            stop(f"{name}/.env is missing. Run  python install.py  once (without --no-env), or create it as described in guide.md.")
    api = web = None
    try:
        step("Starting the backend")
        if listening(8001):
            say("   Port 8001 is already in use: assuming the backend is already running.")
        else:
            api = subprocess.Popen([str(VENV_PY), "-m", "uvicorn", "server:app", "--port", "8001"], cwd=BACKEND)
            if not wait_for(lambda: api_up() or api.poll() is not None, 90, "the backend") or api.poll() is not None:
                stop("The backend did not start. Its message is shown above.")
        say("   Running at http://localhost:8001")
        step("Starting the dashboard (your browser opens by itself when it is ready)")
        if listening(3000):
            say("   Port 3000 is already in use: assuming the dashboard is already running.")
            import webbrowser
            webbrowser.open("http://localhost:3000")
        else:
            web = subprocess.Popen([shutil.which("corepack") or "corepack", "yarn", "start"], cwd=FRONTEND)
            wait_for(lambda: listening(3000) or web.poll() is not None, 180, "the dashboard")
            if web.poll() is not None:
                stop("The dashboard did not start. Its message is shown above.")
        say("\nAgent Company is running:  http://localhost:3000")
        say("Leave this window open while you use it. Press Ctrl+C here to stop everything.\n")
        while (api is None or api.poll() is None) and (web is None or web.poll() is None):
            time.sleep(1)
        say("One of the two programs stopped; shutting the other one down.")
    except KeyboardInterrupt:
        say("\nStopping...")
    finally:
        kill(web)
        kill(api)
        say(f"Stopped. The database keeps running in Docker; stop it with:  docker stop {MONGO}")


def main():
    ap = argparse.ArgumentParser(description="Set up and start Agent Company.")
    ap.add_argument("--start", action="store_true", help="skip the setup and just start the app")
    ap.add_argument("--check", action="store_true", help="only report what is installed")
    ap.add_argument("--no-env", action="store_true", help="do not create backend/.env and frontend/.env")
    a = ap.parse_args()
    if a.start:
        return start()
    missing = check()
    if a.check:
        say("\nEverything needed is here." if not missing else "\nMissing:\n" + "\n".join(f" - {m}" for m in missing))
        return
    if missing:
        stop("install these first, then run this script again:\n" + "\n".join(f" - {m}" for m in missing))
    database()
    backend()
    frontend()
    if a.no_env:
        say("\n== Settings files\n   Skipped (--no-env). Create backend/.env and frontend/.env as described in guide.md.")
    else:
        env_files()
    say("\nSetup is complete.")
    try:
        answer = input("Open the dashboard now? [Y/n] ").strip().lower() if sys.stdin.isatty() else "n"
    except (EOFError, KeyboardInterrupt):
        answer = "n"
    if answer in ("", "y", "yes"):
        start()
    else:
        say("\nTo start it later, run:  python install.py --start")


if __name__ == "__main__":
    main()
