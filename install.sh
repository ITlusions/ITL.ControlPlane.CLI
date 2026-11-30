#!/bin/sh
# Installs itlc plus the 'packages-auth' plugin (a pip keyring backend for transparent auth
# against git.itlusions.com's package registry - see
# ITL.ControlPlane.CLI.Plugins/plugins/packages-auth) and leaves the final
# `itlc login --scope packages` step to you - an unattended script shouldn't log in on your
# behalf.
#
# itlc isn't on PyPI (checked live, 2026-11-30: no matching distribution) - installed straight
# from this repo's own git history instead, which needs no separate publish step to stay
# current.
#
#   curl -sSL https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI/raw/branch/main/install.sh | sh
set -eu

REPO_URL="https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI.git"

PYTHON=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "itlc install: no python3/python found on PATH - install Python 3.10+ first" >&2
  exit 1
fi

echo "Installing itlc from $REPO_URL ..."
"$PYTHON" -m pip install --upgrade "itlc @ git+${REPO_URL}"

echo "Installing the packages-auth plugin ..."
itlc plugins install packages-auth

echo ""
echo "Installed. Next (manual, one-time):"
echo "  itlc login --scope packages"
echo ""
echo "After that, 'pip install <package> --index-url https://git.itlusions.com/api/packages/<org>/pypi/simple/'"
echo "needs no token in the URL - keyring supplies a fresh short-lived one per install."
