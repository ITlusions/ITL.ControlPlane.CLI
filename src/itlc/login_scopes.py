"""
Registry of what `itlc login` can log into - one Keycloak client + cached-context file per
scope, so logging in for one purpose never clobbers another's cached token/refresh_token.
`itlc login` defaults to DEFAULT_SCOPE; `--scope <name>` picks a different one, `--scope all`
logs into every scope in one go.
"""
from pathlib import Path
from typing import NamedTuple, Optional

CONTEXT_DIR = Path.home() / ".itl"


class LoginScope(NamedTuple):
    client_id: str
    # None = InteractiveAuth's own default (~/.itl/context.json)
    context_file: Optional[Path]
    description: str


SCOPES = {
    "controlplane": LoginScope(
        client_id="itl-cli",
        context_file=None,
        description="ITL Control Plane API",
    ),
    "git": LoginScope(
        client_id="forgejo",
        context_file=CONTEXT_DIR / "git-context.json",
        description="git push access to git.itlusions.com (no Personal Access Token)",
    ),
    "packages": LoginScope(
        client_id="forgejo-packages-read",
        context_file=CONTEXT_DIR / "packages-context.json",
        description="pip install access to git.itlusions.com's package registry (no Personal Access Token) - "
        "install 'itlc[keyring]' so pip picks this up automatically, see pip_keyring.py",
    ),
}

DEFAULT_SCOPE = "controlplane"
