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
#   irm https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI/raw/branch/main/install.ps1 | iex

$ErrorActionPreference = "Stop"

$RepoUrl = "https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI.git"

$Python = $null
foreach ($candidate in @("python3", "python", "py")) {
    if (Get-Command $candidate -ErrorAction SilentlyContinue) {
        $Python = $candidate
        break
    }
}
if (-not $Python) {
    Write-Error "itlc install: no python3/python/py found on PATH - install Python 3.10+ first"
    exit 1
}

Write-Host "Installing itlc from $RepoUrl ..."
& $Python -m pip install --upgrade "itlc @ git+$RepoUrl"

Write-Host "Installing the packages-auth plugin ..."
itlc plugins install packages-auth

Write-Host ""
Write-Host "Installed. Next (manual, one-time):"
Write-Host "  itlc login --scope packages"
Write-Host ""
Write-Host "After that, 'pip install <package> --index-url https://git.itlusions.com/api/packages/<org>/pypi/simple/'"
Write-Host "needs no token in the URL - keyring supplies a fresh short-lived one per install."
