# ITL.ControlPlane.CLI — Copilot Instructions

## Project

`itlc` is the unified CLI for the ITL Control Plane platform. It handles OIDC authentication (Keycloak), Kubernetes cluster management, and resource operations (tenants, subscriptions, resource groups, locations, management groups) via the ITL API Gateway using ARM-style URL patterns.

- **Package**: `itlc` v2.0.0
- **Entry point**: `itlc.__main__:cli`
- **Python**: `>=3.10`
- **Framework**: Click

---

## Source Layout

```
src/itlc/
├── __init__.py              # Public exports, __version__
├── __main__.py              # CLI entry point — all top-level commands
├── keycloak_client.py       # KeycloakClient — token fetch, realm discovery
├── token_cache.py           # File-based token cache (~/.itl/token-cache/)
├── interactive_auth.py      # Browser-based OAuth2 PKCE login flow
├── oidc_auth.py             # OIDCConfig, get_oidc_token
├── clusters.py              # ClustersManager, OIDC_CONTEXTS
├── cluster_commands.py      # `itlc cluster` command group
├── core_commands.py         # `itlc tenant/subscription/resourcegroup/location/managementgroup`
├── controlplane_client.py   # ControlPlaneClient — HTTP to API Gateway
├── server_onboarding.py     # ServerOnboardingClient
├── kubectl_oidc_setup.py    # KubectlOIDCSetup — writes kubeconfig OIDC contexts
└── plugins/
    ├── arm.py               # `itlc arm` — requires itlc[arm]
    ├── policy.py            # `itlc policy` — requires itlc[policy]
    └── seed.py              # `itlc seed` — requires itlc[seed]
```

---

## Documentation

The `docs/` directory is the authoritative reference for this project. It covers authentication flows, API usage, OIDC setup, cluster management, and more.

### Rules
- **Always consult `docs/` first** before answering questions about the CLI, its commands, or its architecture.
- **If docs are incomplete or missing coverage**, fall back to reading the source code directly — trace the call chain, read the relevant module(s), and reason about behaviour as an experienced developer who can quickly understand unfamiliar code.
- **Always update `docs/`** when adding or changing commands, options, environment variables, auth flows, or architecture decisions.
- Do not leave docs out of sync with the code — if a command changes signature, the matching doc file must be updated in the same change.
- New command groups → add or update the relevant file under `docs/`.
- New plugins → document installation, usage, and required extras in `docs/`.

### Key doc files

| File | Covers |
|---|---|
| `docs/OIDC_SETUP.md` | Keycloak OIDC login, `itlc configure oidc` |
| `docs/CLUSTER_MANAGEMENT.md` | `itlc cluster` usage |
| `docs/INSTALLATION.md` | Install options, extras, CI/CD |
| `docs/ARCHITECTURE.md` | Internal design, modules, auth flow |
| `docs/API_REFERENCE.md` | All commands and options |

---

## Coding Rules

### Imports
- Always use **relative imports** inside the `itlc` package: `from .keycloak_client import KeycloakClient`
- Never import from `itlc_auth` — that package no longer exists. All auth logic is internal.
- Never import plugin modules at the top level of `__main__.py`.

### Plugin system
Plugins live in `src/itlc/plugins/` and are only loaded when their optional extra is installed. Use the lazy-load pattern in `__main__.py`:

```python
def _register_arm_plugin():
    try:
        from .plugins.arm import arm
        cli.add_command(arm)
    except ImportError:
        @cli.command("arm")
        def _arm_stub():
            click.echo("Run: pip install itlc[arm]")
_register_arm_plugin()
```

### Output format
Every resource command must support `--output` / `-o` with values `json` (default pretty JSON) and `table`. Use `click.echo(json.dumps(data, indent=2))` for JSON. Do **not** use third-party table libraries.

### API client
`ControlPlaneClient` always talks to the API Gateway. Default URL: `http://localhost:8081`. Uses ARM-style resource paths:
```
/subscriptions/{sub}/resourceGroups/{rg}/providers/ITL.Compute/virtualMachines/{name}
```
Global resources use `SYSTEM_TENANT_GUID = "00000000-0000-0000-0000-000000000001"`.

### Token cache
Tokens are stored in `~/.itl/token-cache/` with md5-hashed filenames. Refreshed 5 min before expiry. Never write tokens to plaintext config files.

### Environment variables
| Variable | Default | Purpose |
|---|---|---|
| `CONTROLPLANE_API_URL` | `http://localhost:8081` | API Gateway URL |
| `CONTROLPLANE_TOKEN` | — | Pre-set token (CI/CD) |
| `KEYCLOAK_URL` | `https://sts.itlusions.com` | Keycloak base URL |
| `KEYCLOAK_REALM` | `itlusions` | Default realm |

---

## Command Groups

| Command | Module | Description |
|---|---|---|
| `itlc login` | `__main__.py` | Browser-based interactive login |
| `itlc logout` | `__main__.py` | Remove cached token |
| `itlc whoami` | `__main__.py` | Show current user from token |
| `itlc get-token` | `__main__.py` | Get service account token |
| `itlc inspect` | `__main__.py` | Decode JWT (no validation) |
| `itlc introspect` | `__main__.py` | Validate token with Keycloak |
| `itlc cache-list` | `__main__.py` | List cached tokens |
| `itlc clear-cache` | `__main__.py` | Delete token cache |
| `itlc config` | `__main__.py` | Show active configuration |
| `itlc realm` | `__main__.py` | Realm list/discover/set/show |
| `itlc configure oidc` | `__main__.py` | Write OIDC kubeconfig contexts |
| `itlc cluster` | `cluster_commands.py` | Add/list/remove clusters |
| `itlc tenant` | `core_commands.py` | CRUD tenants |
| `itlc subscription` | `core_commands.py` | CRUD subscriptions |
| `itlc resourcegroup` | `core_commands.py` | CRUD resource groups |
| `itlc location` | `core_commands.py` | CRUD locations |
| `itlc managementgroup` | `core_commands.py` | CRUD management groups |
| `itlc arm` | `plugins/arm.py` | ARM deploy/convert *(itlc[arm])* |
| `itlc policy` | `plugins/policy.py` | Policy generation *(itlc[policy])* |
| `itlc seed` | `plugins/seed.py` | Seed data *(itlc[seed])* |

---

## How to Add a New Command Group

1. Create `src/itlc/my_commands.py` with a `@click.group()`
2. Add a relative import + `cli.add_command()` in `__main__.py`
3. Support `--output json/table` on every subcommand
4. Mirror the pattern in `core_commands.py`

## How to Add a New Plugin

1. Create `src/itlc/plugins/my_plugin.py` with a `@click.group()`
2. Add a `_register_my_plugin()` lazy-loader at the bottom of `__main__.py`
3. Add the optional extra to `pyproject.toml`:
   ```toml
   [project.optional-dependencies]
   my-extra = ["my-package>=1.0.0"]
   ```

---

## Install & Test

```bash
pip install -e ".[dev]"
pytest tests/ -v
pytest tests/ -v --cov=itlc --cov-report=term
```
