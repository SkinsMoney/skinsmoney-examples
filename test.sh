#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
export GOPROXY=off GOTOOLCHAIN=local GOWORK=off
unset NODE_USE_ENV_PROXY
exec python3 -EB sandbox.py "$@"
