#!/usr/bin/env bash
# AgentOS installer for Linux. Installs Python 3.11+, Node.js 18+ and Git when they are missing (after asking once),
# gets the code, then runs the AgentOS setup.
#
#   curl -fsSL https://raw.githubusercontent.com/Shaf2665/agent-company/main/scripts/bootstrap.sh | bash
#
# From a copy of the repository, run ./install.sh instead. Set AGENTOS_DIR to choose where the code goes
# (default: ~/agent-company). Supports apt (Ubuntu, Debian, Mint), dnf (Fedora, RHEL, Rocky, Alma) and pacman (Arch).
set -euo pipefail

REPO_URL="https://github.com/Shaf2665/agent-company.git"
NODE_MAJOR=22

say() { printf '%s\n' "$*"; }

# Prompts read the keyboard even when this script itself arrives through a pipe (curl ... | bash).
ask() {
    local answer=""
    if (exec </dev/tty) 2>/dev/null; then read -r -p "$1 [Y/n] " answer </dev/tty || true; fi
    case "${answer,,}" in ""|y|yes) return 0 ;; *) return 1 ;; esac
}

find_python() {
    for p in python3.13 python3.12 python3.11 python3; do
        if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
            echo "$p"; return 0
        fi
    done
    return 1
}

node_ok() {
    command -v node >/dev/null 2>&1 || return 1
    local major; major="$(node --version | sed 's/^v//; s/\..*//')"
    [ "$major" -ge 18 ] 2>/dev/null && { command -v corepack >/dev/null 2>&1 || command -v npx >/dev/null 2>&1; }
}

SUDO=""
if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then SUDO="sudo"; fi

# Runs a command as root: directly when we are root already, else through sudo.
as_root() { if [ -n "$SUDO" ]; then sudo "$@"; else "$@"; fi; }

install_with_apt() {
    as_root apt-get update
    as_root apt-get install -y git curl ca-certificates python3 python3-venv
    if ! find_python >/dev/null; then  # Ubuntu 22.04 ships 3.10 as python3 but offers 3.11 alongside
        as_root apt-get install -y python3.11 python3.11-venv || true
    fi
    if ! node_ok; then
        say "Adding the NodeSource repository for Node.js $NODE_MAJOR (your distribution's Node.js is missing or too old)..."
        curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | as_root bash -
        as_root apt-get install -y nodejs
    fi
}

install_with_dnf() {
    as_root dnf install -y git python3
    command -v curl >/dev/null 2>&1 || as_root dnf install -y curl  # RHEL ships curl-minimal, which conflicts with curl
    if ! find_python >/dev/null; then  # RHEL 9 ships 3.9 as python3 but offers newer versions alongside
        as_root dnf install -y python3.12 || as_root dnf install -y python3.11 || true
    fi
    if ! node_ok; then
        say "Adding the NodeSource repository for Node.js $NODE_MAJOR..."
        curl -fsSL "https://rpm.nodesource.com/setup_${NODE_MAJOR}.x" | as_root bash -
        as_root dnf install -y nodejs
    fi
}

install_with_pacman() {
    as_root pacman -Sy --needed --noconfirm git curl python nodejs npm
}

say ""
say "AgentOS setup"
say "============="

missing=()
find_python >/dev/null || missing+=("Python 3.11 or newer (with venv)")
node_ok || missing+=("Node.js $NODE_MAJOR")
command -v git >/dev/null 2>&1 || missing+=("Git")

if [ "${#missing[@]}" -gt 0 ]; then
    say ""
    say "AgentOS needs these programs, which are not installed yet:"
    for m in "${missing[@]}"; do say "  - $m"; done
    if [ "$(id -u)" -ne 0 ] && [ -z "$SUDO" ]; then
        say "They need administrator rights to install, and sudo is not available. Install them yourself, then run this again."
        exit 1
    fi
    if command -v apt-get >/dev/null 2>&1; then manager=apt
    elif command -v dnf >/dev/null 2>&1; then manager=dnf
    elif command -v pacman >/dev/null 2>&1; then manager=pacman
    else
        say "This system's package manager is not supported by the installer. Install them yourself, then run this again."
        exit 1
    fi
    if ! ask "Install them now with $manager? You may be asked for your password."; then
        say "Nothing was installed. Install them yourself, then run this again."
        exit 1
    fi
    "install_with_$manager"
fi

PY="$(find_python)" || { say "Python 3.11+ could not be installed automatically. Install it yourself, then run this again."; exit 1; }
node_ok || { say "Node.js 18+ could not be installed automatically. Install it from https://nodejs.org, then run this again."; exit 1; }

# Where the code is: this copy of the repository when started from it, else a fresh clone.
here="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." 2>/dev/null && pwd || true)"
if [ -n "$here" ] && [ -f "$here/install.py" ]; then
    dir="$here"
else
    dir="${AGENTOS_DIR:-$HOME/agent-company}"
    if [ -d "$dir/.git" ]; then
        say "Updating the copy in $dir..."
        git -C "$dir" pull --ff-only
    else
        say "Downloading AgentOS into $dir..."
        git clone --depth 1 "$REPO_URL" "$dir"
    fi
fi

# Arrived through a pipe (curl ... | bash)? Give the setup the keyboard, when there is one, so it can ask its questions.
if [ ! -t 0 ] && (exec </dev/tty) 2>/dev/null; then
    exec "$PY" "$dir/install.py" install "$@" </dev/tty
fi
exec "$PY" "$dir/install.py" install "$@"
