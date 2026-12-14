# Authentication

ITL Token CLI authentication methods and realm management.

## 📚 Documentation

### Core Concepts

1. **[Interactive Login](INTERACTIVE_LOGIN.md)**
   - Azure CLI-style browser-based authentication
   - Token caching & auto-refresh
   - Multi-realm support

2. **[Token CLI Integration](TOKEN_CLI_INTEGRATION.md)**
   - Service account authentication (CI/CD)
   - Token inspection & validation
   - Integration examples

### Advanced Topics

   - Automatic realm detection
   - Multi-tenant setup
   - Realm switching

4. **[Realm Isolation](REALM_ISOLATION.md)**
   - Security boundaries
   - Cross-realm access
   - Best practices

5. **[WebFinger Issuer Discovery](WEBFINGER_DISCOVERY.md)**
   - Off by default
   - Discover which server/realm to use from an identifier, for multi-organization setups
   - Always fails back to the existing hardcoded defaults

## 🚀 Quick Start

### Interactive Login (Developers)
```bash
# Login with browser
itlc login

# Get token
TOKEN=$(itlc get-token --output=token)

# Use token
curl -H "Authorization: Bearer $TOKEN" https://api.example.com
```

### Service Account (CI/CD)
```bash
# Client ID from the environment; secret from a file (or --client-secret-stdin)
export KEYCLOAK_CLIENT_ID=my-service

# Get token
TOKEN=$(itlc get-token --client-secret-file ~/.itl/my-service.secret --output=token)
```

`KEYCLOAK_CLIENT_SECRET` is no longer read. Client secrets are never accepted as a flag value or an environment variable.

### Multi-Realm
```bash
# List realms

# Switch realm

# Get token for current realm
itlc get-token
```

## 🔑 Authentication Methods

| Method | Use Case | Example |
|--------|----------|---------|
| **Interactive** | Developer workstations | `itlc login` |
| **Service Account** | CI/CD pipelines | `KEYCLOAK_CLIENT_ID=...` |
| **Device Code** | Headless servers | `itlc login --device` |

## 📖 Related Documentation

- [Getting Started](../getting-started/INSTALLATION.md) - Initial setup
- [Kubernetes Integration](../kubernetes/) - K8s OIDC configuration
- [PIM](../pim/) - Privilege elevation workflows

## Command Reference

```bash
# Authentication
itlc login                    # Interactive browser login
itlc logout                   # Clear cached tokens
itlc whoami                   # Show current user

# Token Management
itlc get-token                # Get access token
itlc get-token --output=token # Token only (for scripts)
itlc get-token --resource controlplane --output=token | itlc inspect --token-stdin --decode   # Decode JWT (unverified)
itlc get-token --resource controlplane --output=token | itlc introspect --token-stdin --client-id=<id> --client-secret-file <path>   # Ask Keycloak if the token is active

# Realm Management
itlc realm show               # Show current realm

# Cache Management
```
