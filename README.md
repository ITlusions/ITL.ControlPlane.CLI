# ITL Control Plane CLI (`itlc`)

![Status](https://img.shields.io/badge/status-alpha-orange?style=flat-square)
![Development](https://img.shields.io/badge/development-in%20progress-yellow?style=flat-square)

> **Alpha** - This project is under active development. APIs, data models, and behaviour may change without notice.

Unified management CLI for the ITL Control Plane platform.

## Installation

```bash
pip install itlc
```

Plugins (`arm`, `policy`, `seed`, ...) are no longer `itlc` extras - they're independent
packages in [ITL.ControlPlane.CLI.Plugins](https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI.Plugins),
installed via `itlc plugins install <name>` (see below).

## Quick Start

```bash
# Login interactively (browser) for the ITL Control Plane API
itlc login

# Login without a local browser (device code)
itlc login --device

# Login for git push access to git.itlusions.com - no Personal Access Token
itlc login --scope git
git config --global credential.https://git.itlusions.com.helper "!itlc git credential"

# Log into everything in one go
itlc login --scope all

# Who am I?
itlc whoami
itlc whoami --scope git

# Inspect a JWT (decodes only; the signature is not checked)
itlc get-token --resource controlplane --output=token | itlc inspect --token-stdin --decode

# List tenants / subscriptions / resource groups
itlc tenant list
itlc subscription list
itlc resourcegroup list

# Plugins
itlc plugins available
itlc plugins install arm
itlc arm deploy create -n my-deployment -f template.json
itlc arm convert template.json -o __main__.py
```

## Command Reference

| Group              | Commands                                       | Requires |
|--------------------|-------------------------------------------------|----------|
| `login`            | browser/device login; `--scope controlplane\|git\|all` | core |
| `whoami` / `logout`| current auth status / clear it; same `--scope`  | core |
| `git credential`   | git credential-helper protocol (used by git itself, not run by hand) | core |
| `get-token`        | service account token                          | core |
| `inspect`          | decode/inspect JWT                             | core |
| `introspect`       | Keycloak token introspection                   | core |
| `realm`            | list / switch Keycloak realms                  | core |
| `cluster`          | add / list / remove / validate clusters        | core |
| `configure`        | configure OIDC + kubeconfig                    | core |
| `tenant`           | create / list / get / update / delete          | core |
| `subscription`     | create / list / get / update / delete          | core |
| `resourcegroup`    | create / list / get / update / delete          | core |
| `location`         | list locations                                 | core |
| `managementgroup`  | create / list / get / update / delete          | core |
| `plugins`          | `available` / `install <name>` / `list`        | core |
| `arm deploy`       | create / delete ARM deployments                | plugin: `itlc plugins install arm` |
| `arm convert`      | convert ARM template to Pulumi DSL             | plugin: `itlc plugins install arm` |
| `policy`           | generate / deploy / validate / compliance      | plugin: `itlc plugins install policy` |
| `seed`             | all / tenants / locations / subscriptions / …  | plugin: `itlc plugins install seed` |

See [ITL.ControlPlane.CLI.Plugins](https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI.Plugins)
for the full plugin ecosystem (how to install one, write one, or add a new one to the index).

## Environment Variables

| Variable                   | Description                            |
|----------------------------|----------------------------------------|
| `KEYCLOAK_URL`             | Keycloak server URL                    |
| `KEYCLOAK_REALM`           | Keycloak realm                         |
| `KEYCLOAK_CLIENT_ID`       | Service account client ID              |
| `KEYCLOAK_CLIENT_SECRET`   | Not read; use `--client-secret-stdin`/`--client-secret-file` |
| `CONTROLPLANE_API_URL`     | ITL Control Plane API Gateway URL      |
| `CONTROLPLANE_TOKEN`       | Not read; use `itlc login` or `--token-stdin` |
| `DATABASE_URL`             | PostgreSQL connection string (seed)    |

## Configuration precedence

Each setting comes from the first source that provides it:

| Setting | Order (first one wins) |
|---------|------------------------|
| API URL | `--api-url`, then `CONTROLPLANE_API_URL`, then `https://localhost:8081` |
| Keycloak URL and realm | `--keycloak-url` / `--realm`, then WebFinger discovery (only when `ITLC_WEBFINGER_ENABLED` is set), then `KEYCLOAK_URL` / `KEYCLOAK_REALM`, then the built-in ITlusions defaults |
| Client ID | `--client-id`, then `KEYCLOAK_CLIENT_ID`, then the mounted secret `/etc/secrets/keycloak/client-id` |
| Client secret | `--client-secret-stdin`, then `--client-secret-file`, then a hidden prompt in a terminal, then the mounted secret. Environment variables are never read for the secret. |
| API token | `--token-stdin`, then the session saved by `itlc login` |

`itlc config` prints the Keycloak and client values the process currently sees.

## Shell completion

itlc uses click's built-in completion. Generate the script for your shell and load it:

```bash
# bash (add to ~/.bashrc)
eval "$(_ITLC_COMPLETE=bash_source itlc)"

# zsh (add to ~/.zshrc)
eval "$(_ITLC_COMPLETE=zsh_source itlc)"
```

PowerShell and fish are supported by click with `_ITLC_COMPLETE=powershell_source` and `fish_source`.

## Architecture

This repo is the **single home** for the `itlc` entry point and everything core (auth,
clusters, tenants, resources, git-login). It has no built-in knowledge of any specific plugin
name - `src/itlc/plugin_manager.py` discovers whatever's installed via the `itlc.plugins`
(and `itlc.hooks`) entry-point groups at startup:

```
itlc                                        (this repo - core only)
└── plugin_manager.py                       discovers "itlc.plugins" entry points

ITL.ControlPlane.CLI.Plugins                (separate repo)
├── arm      → itlc-arm      → itl-controlplane-sdk
├── policy   → itlc-policy   → itl-policy-builder
└── seed     → itlc-seed     → itl-controlplane-sdk
```

`Plugin`/`PluginSource`, the shared base classes a plugin package builds on, live in
`itl_controlplane_sdk.plugin` - itlc hard-depends on `itl-controlplane-sdk[cli]` for these.

A plugin whose own dependency isn't installed fails to load with a warning, not a crash -
`itlc plugins list` shows what actually loaded; `itlc plugins available` shows install status
independent of that.

## Docker

```dockerfile
FROM ghcr.io/itlusions/itlc:latest
```

Or build locally:

```bash
docker build -t itlc .
docker run --rm itlc whoami
```

## Development

```bash
# Install with all extras in editable mode
pip install -e ".[dev]"

# Run tests
pytest

# Lint / format
ruff check src/
black src/
```

## Related Repos

| Repo                                      | Description                        |
|-------------------------------------------|------------------------------------|
| [ITLAuth](../ITLAuth)                     | Keycloak/OIDC core + itlc-auth pkg |
| [ITL.ControlPlane.CLI.Plugins](https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI.Plugins) | arm/policy/seed and future itlc plugins |
| [ITL.ControlPanel.SDK](../ITL.ControlPanel.SDK) | SDK, ARM tooling, seed CLI, `Plugin`/`PluginSource` base classes |
| [ITL.ControlPanel.PolicyBuilder](../ITL.ControlPanel.PolicyBuilder) | Policy builder |
| [ITL.ControlPlane.Api](../ITL.ControlPlane.Api) | API Gateway                  |
# trivial change to verify feature/develop auto-publish
# fresh verification 1796080307
