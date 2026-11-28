# Antigravity on Linux (short design)

## Why
The owner wants Google's coding agent on Linux machines such as a VPS. The first idea, Gemini CLI, is no longer possible: since 18 June 2026 Google stopped serving Gemini CLI to personal accounts (Code Assist for individuals, Google AI Pro and Ultra) and moved them to Antigravity. A test run with the owner's Google AI Pro account was refused with "This client is no longer supported for Gemini Code Assist for individuals". Antigravity's own CLI, `agy`, runs on Linux, so Antigravity becomes the Google provider everywhere.

## Goals
- Antigravity works on Linux exactly as on Windows: detection, read-only runs, models and usage.
- Installing it on Linux is one documented command.
- No AgentOS code treats `gemini` as Antigravity any more.

## Non-goals
- Gemini CLI with a pay-per-use API key: dropped on the owner's decision.
- Signing in from the dashboard: that is the next project.

## Approaches
1. **Antigravity everywhere (picked by the owner).** `agy` has a Linux build, and AgentOS already runs it read-only (`--mode plan`, verified during onboarding work).
2. Gemini CLI as a separate provider. Rejected: personal plans can no longer use it.

## Facts checked
- **Install:** `curl -fsSL https://antigravity.google/cli/install.sh | bash`. I read the script: it downloads from Google's update server, checks a SHA-512 checksum, installs `~/.local/bin/agy`, then runs `agy install` to put that folder on the PATH.
  - It needs glibc 2.28 or newer (Ubuntu 20.04+, Debian 10+, RHEL 8+); a musl build exists.
  - `agy` updates itself.
- **Sign-in:** over SSH, `agy` prints a sign-in link.
- **Models:** `agy models` lists live models (Gemini 4 Neon, Carbon, Argon, …).

## Design
**Backend:**
- `catalog.py`: Antigravity's `cli` becomes `agy`, and `CLI_DEFAULT_MODELS["antigravity"] = ["default"]`. The live list comes from `agy models`, and fixed names go stale.
- `cli.py`:
  - `_which` also looks in `~/.local/bin`, because a background service (systemd) or a shell started before the install may not have that folder on its PATH.
  - The model listing no longer checks the program name, since `agy` is the only program.
- `connector_agent.py`: Antigravity is `["agy"]` only (no `gemini` or `antigravity` programs), its fallback models are `["default"]`, and the `agy` branch no longer checks the program name.

**Installer and docs:**
- `install.py`: on Linux and macOS, the Antigravity hint is the install command; Windows keeps "see antigravity.google".
- README and guide: the Antigravity install command for Linux, sign in by running `agy` once (over SSH it prints a link), and a note that Gemini CLI no longer works with personal Google plans.
- PRD entry.

## Tests
- `_which` finds `~/.local/bin/agy` when it is not on the PATH.
- The connector lists only `agy` for Antigravity, and the catalog names `agy`.
