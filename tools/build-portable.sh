#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
MIGRAZIONE_BUILD_PYTHON=${MIGRAZIONE_PYTHON:-.venv/bin/python}
exec "$MIGRAZIONE_BUILD_PYTHON" -m PyInstaller --clean --noconfirm packaging/migrazione-linux.spec
