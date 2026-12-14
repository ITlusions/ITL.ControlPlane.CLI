````markdown
# ITL Token CLI - Quick Reference

## Installation

```bash
pip install itlc
```

## Environment Setup

```bash
export KEYCLOAK_CLIENT_ID=your-service-account
export KEYCLOAK_URL=https://sts.itlusions.com  # Optional
export KEYCLOAK_REALM=itlusions                # Optional
```

The client secret is not read from the environment (`KEYCLOAK_CLIENT_SECRET` was removed). Pass it with `--client-secret-file PATH` or `--client-secret-stdin`, or enter it at the hidden prompt in a terminal.

## Commands

| Command | Description | Example |
|---------|-------------|---------|
| `itlc get-token` | Get access token | `itlc get-token --output=token` |
| `itlc config` | Show configuration | `itlc config` |
| `itlc inspect` | Decode a JWT from stdin (`--token-stdin`), unverified | `itlc get-token --resource controlplane --output=token \| itlc inspect --token-stdin --decode` |
| `itlc introspect` | Ask Keycloak if a token is active (token from stdin) | `itlc get-token --resource controlplane --output=token \| itlc introspect --token-stdin --client-id=<id> --client-secret-file <path>` |

Not in the CLI: `cache-list`, `clear-cache` (use `itlc logout`), `token revoke`, `--profile`, `login --non-interactive`, `save-to-vault`.

---

Made by ITlusions

````
