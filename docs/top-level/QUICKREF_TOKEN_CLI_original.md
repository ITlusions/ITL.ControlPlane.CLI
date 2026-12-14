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
| `itlc cache-list` | List cached tokens | `itlc cache-list` |
| `itlc clear-cache --all` | Clear cache | `itlc clear-cache --all` |
| `itlc inspect <token>` | Inspect JWT (`-` reads the token from stdin) | `itlc get-token --output=token \| itlc inspect - --decode` |
| `itlc introspect <token>` | Validate token (`-` reads from stdin) | `itlc get-token --output=token \| itlc introspect -` |

---

Made by ITlusions

````
