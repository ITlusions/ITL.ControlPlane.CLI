# ITL Token CLI Integration Guide

The **ITL Token CLI** (`itlc`) has been successfully integrated into the ITL Control Plane CLI project!

## Installation

The CLI is automatically installed when you install ITL Control Plane CLI:

```bash
# Install ITL Control Plane CLI with token CLI
cd d:\repos\ITL Control Plane CLI
pip install -e .

# Verify installation
itlc --version
itlc --help
```

## What Was Added

### New Package: `src/itlc/`

```
src/itlc/
├── __init__.py           # Package exports
├── __main__.py           # CLI entry point (342 lines)
├── keycloak_client.py    # Keycloak client (120 lines)
└── README.md             # Usage documentation
```

### Updated Files

1. **setup.py**
   - Added `click>=8.0.0` dependency
   - Added `itlc` console script entry point

2. **pyproject.toml**
   - Added `click>=8.0.0` to dependencies
   - Added `itlc` to project.scripts
   - Updated package discovery

3. **requirements.txt**
   - Added `click>=8.0.0`

4. **README.md**
   - Added token CLI to features list
   - Added new section documenting CLI usage

5. **New Files**
   - `test_token_cli.py` - Installation verification script

## Available Commands

```bash
# Get access token (secret from a file, or piped in with --client-secret-stdin)
itlc get-token --client-id=<id> --client-secret-file <path-to-secret-file>

# Show configuration
itlc config

# Inspect a token (decodes only, the signature is not checked)
itlc get-token --resource controlplane --output=token | itlc inspect --token-stdin --decode

# Introspect a token (validate with Keycloak)
itlc get-token --resource controlplane --output=token | itlc introspect --token-stdin --client-id=<id> --client-secret-file <path>
```

## Environment Variables

Set these for automatic credential discovery:

```powershell
# Keycloak configuration
$env:KEYCLOAK_URL = "https://sts.itlusions.com"
$env:KEYCLOAK_REALM = "itlusions"

# Service account ID (not a secret)
$env:KEYCLOAK_CLIENT_ID = "your-service-account"
```

The client secret is never read from an environment variable. `KEYCLOAK_CLIENT_SECRET` and `ITL_CLIENT_SECRET` were removed. Supply the secret with `--client-secret-stdin`, `--client-secret-file PATH`, or a hidden prompt in a terminal. In Kubernetes, mount the secret as files in `/etc/secrets/keycloak/` (`client-id` and `client-secret`) and `itlc` picks them up without any environment variable.

## Token Cache

Tokens are cached at:

Cache files use MD5-hashed filenames for security.

## Integration with ITL Website

The CLI tool complements the ITL website token generation:

1. **Web UI** (https://www.itlusions.nl/api-tokens):
   - Generate service accounts via web interface
   - Visual token management
   - Revoke tokens via dashboard

2. **CLI** (`itlc`):
   - Get access tokens using service account credentials
   - Inspect and introspect tokens
   - Manage token cache
   - CI/CD automation

## Usage Examples

### Basic Token Acquisition

```bash
# Client ID from the environment; secret from a file readable only by the script user
export KEYCLOAK_CLIENT_ID=my-service-account

# Get token (kept in a shell variable only; never export it or print it)
TOKEN=$(itlc get-token --client-secret-file ~/.itl/my-service-account.secret --output token)
curl -H "Authorization: Bearer $TOKEN" https://api.example.com/data
```

### CI/CD Pipeline

```yaml
# GitHub Actions example: the secret goes in on stdin, never on the command line
- name: Get API Token
  env:
    CLIENT_ID: ${{ secrets.KEYCLOAK_CLIENT_ID }}
    CLIENT_SECRET: ${{ secrets.KEYCLOAK_CLIENT_SECRET }}
  run: |
    printf '%s' "$CLIENT_SECRET" | itlc get-token \
      --client-id="$CLIENT_ID" \
      --client-secret-stdin \
      --output=token > "$RUNNER_TEMP/api-token"
    chmod 600 "$RUNNER_TEMP/api-token"

- name: Call API
  run: |
    curl -H "Authorization: Bearer $(cat "$RUNNER_TEMP/api-token")" \
      https://api.example.com/deploy
```

### Kubernetes Job

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: api-job
spec:
  template:
    spec:
      containers:
      - name: job
        image: python:3.11
        command:
          - sh
          - -c
          - |
            pip install itlc
            TOKEN=$(itlc get-token --output=token)
            curl -H "Authorization: Bearer $TOKEN" https://api.example.com/data
        volumeMounts:
        - name: keycloak-credentials
          mountPath: /etc/secrets/keycloak
          readOnly: true
      volumes:
      - name: keycloak-credentials
        secret:
          secretName: keycloak-credentials
          items:
          - key: client-id
            path: client-id
          - key: client-secret
            path: client-secret
```

The Secret is mounted as files, so no credential is set as an environment variable. `itlc get-token` reads `/etc/secrets/keycloak/client-id` and `/etc/secrets/keycloak/client-secret` when no secret option is given.

## Testing

Run the test script to verify installation:

```bash
cd d:\repos\ITL Control Plane CLI
python test_token_cli.py
```

Expected output:
```
============================================================
ITL Token Manager CLI - Installation Test
============================================================
[✓] CLI installed: itlc, version 1.0.0
[✓] Help command works
[✓] Config command works
[✓] Python imports work
============================================================
Results: 5 passed, 0 failed
============================================================
```

## Comparison with Azure kubelogin

| Feature | Azure kubelogin | ITL Token CLI |
|---------|----------------|---------------|
| Get token | ✅ | ✅ |
| Token cache | ✅ | ✅ |
| Env variables | ✅ | ✅ |
| JWT inspection | ❌ | ✅ |
| Token introspection | ❌ | ✅ |
| Cache management | ❌ | ✅ |
| Device code flow | ✅ | ⏳ Planned |
| Workload identity | ✅ | ⏳ Planned |

## Future Enhancements

1. **Device Code Flow**: Headless authentication for interactive use
2. **Workload Identity**: Kubernetes ServiceAccount → Keycloak mapping
3. **Token Rotation**: Automatic refresh before expiry
4. **Batch Operations**: Manage multiple service accounts
5. **Multi-Tenant Support**: Switch between Keycloak realms

## Architecture

```
itlc CLI
│
├─ keycloak_client.py
│  └─ KeycloakClient
│     ├─ get_access_token()
│     ├─ introspect_token()
│     └─ get_credentials_from_env()
│
│  └─ TokenCache
│     ├─ save_token()
│     ├─ get_token()
│     ├─ delete_token()
│     └─ list_cached()
│
└─ __main__.py (CLI)
   ├─ get-token: Acquire tokens
   ├─ inspect: Decode JWT
   ├─ introspect: Validate with Keycloak
   └─ config: Show configuration
```

## Troubleshooting

### Command Not Found

```bash
# Reinstall package
cd d:\repos\ITL Control Plane CLI
pip install --force-reinstall -e .

# Verify PATH
which itlc  # Linux/Mac
where itlc  # Windows
```

### Import Errors

```bash
# Verify installation
pip list | grep itlc

# Reinstall dependencies
pip install -r requirements.txt
```

### Token Acquisition Fails

```bash
# Check configuration
itlc config

# Test manually
itlc get-token \
  --client-id=test \
  --client-secret-file ./test.secret \
  --keycloak-url=https://sts.itlusions.com \
  --realm=itlusions \
  --output=json
```

### Cache Issues

```bash
# Clear all cache

# Check cache location
```

## Contributing

To add new commands:

1. Add command function to `__main__.py`
2. Use `@cli.command()` decorator
3. Add Click options/arguments
4. Update README.md with usage examples
5. Test installation: `pip install -e .`

## Links

- [Token CLI README](src/itl_token_cli/README.md)
- [ITL Control Plane CLI Main README](README.md)
- [Keycloak API Tokens Documentation](../itl.website/docs/KEYCLOAK_API_TOKENS.md)

---

Made by [ITlusions](https://www.itlusions.com)
