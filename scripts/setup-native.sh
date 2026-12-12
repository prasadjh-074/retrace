#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3.12 -m venv .venv
if [ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ]; then
    .venv/bin/python -m pip install -r requirements-macos-arm64.lock.txt
else
    .venv/bin/python -m pip install -r requirements-dev.txt
fi
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python scripts/native_runtime.py
if [ ! -f .env ]; then
    .venv/bin/retrace init-env
fi
