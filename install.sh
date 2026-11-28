#!/bin/sh
# Installs what AgentOS needs (Python, Node.js, Git) and then AgentOS itself.
exec bash "$(dirname "$0")/scripts/bootstrap.sh" "$@"
