# Getting Started

Quick start guides for ITL Control Plane CLI setup and configuration.

## 📚 Documentation

1. **[Installation](INSTALLATION.md)**
   - Prerequisites
   - Installation methods (pip, source)
   - Configuration
   - First login

## 🚀 Quick Start (60 seconds)

### Install
```bash
pip install itlc
```

### Login
```bash
# Interactive login (browser opens)
itlc login

# Verify
itlc whoami
```

### Get Token
```bash
# For scripts
TOKEN=$(itlc get-token --output=token)

# Use token
curl -H "Authorization: Bearer $TOKEN" https://api.example.com
```

**That's it!** 🎉

## 📖 Next Steps

### For Developers
1. [Interactive Login Guide](../authentication/INTERACTIVE_LOGIN.md)
2. [Token CLI Integration](../authentication/TOKEN_CLI_INTEGRATION.md)
3. [Kubernetes Setup](../kubernetes/APISERVER-OIDC-SETUP.md)

### For Administrators
1. [Keycloak Setup](../kubernetes/CUSTOM_STS_SETUP.md)
2. [PIM Deployment](../pim/KEYCLOAK_PIM_IMPLEMENTATIE.md)
3. [Agent Deployment](../pim/PRIVILEGE_AGENT.md)

### For DevOps
1. [Service Accounts](../kubernetes/SERVICE-ACCOUNTS.md)
2. [CI/CD Integration](../authentication/TOKEN_CLI_INTEGRATION.md#cicd-examples)
3. [Troubleshooting](../kubernetes/TROUBLESHOOTING.md)

## 🎯 Common Use Cases

### Kubernetes Access
```bash
# 1. Login
itlc login

# 2. Configure kubectl
kubectl config set-credentials user@company.com \
  --exec-command=itlc \
  --exec-arg=get-token \
  --exec-arg=--output=token

# 3. Use kubectl
kubectl get pods
```

### API Access (CI/CD)
```bash
# Client ID from the environment; secret from a file or stdin (never an environment variable)
export KEYCLOAK_CLIENT_ID=my-service

# Get token
TOKEN=$(itlc get-token --client-secret-file ~/.itl/my-service.secret --output=token)

# Call API
curl -H "Authorization: Bearer $TOKEN" \
  https://api.company.com/v1/resources
```

### Temporary Privilege Elevation
```bash
# Request admin access (PIM)
itlc elevate --role=cluster-admin --duration=2h \
  --reason="Deploy critical patch"

# Use elevated access
kubectl apply -f critical-patch.yaml

# Access auto-revokes after 2h
```

## 🔧 Configuration

### Environment Variables
```bash
# Keycloak URL (optional, default: https://sts.itlusions.com)
export KEYCLOAK_URL=https://keycloak.company.com

# Realm (optional, default: itlusions)
export KEYCLOAK_REALM=production

# Service account client ID (for automation); pass the secret with --client-secret-file
# or --client-secret-stdin. KEYCLOAK_CLIENT_SECRET is no longer read.
export KEYCLOAK_CLIENT_ID=my-service
```

### Config File
```bash
# Create config directory
mkdir -p ~/.itl

# Edit config
cat > ~/.itl/config.yaml <<EOF
keycloak_url: https://keycloak.company.com
realm: production
EOF
```

### kubectl itl Plugin

`scripts/kubectl-itl.py` forwards `kubectl itl <args>` to `itlc`. `itlc` must be on PATH.

Linux / WSL:
```bash
cp scripts/kubectl-itl.py ~/.local/bin/kubectl-itl
chmod +x ~/.local/bin/kubectl-itl
kubectl itl --help
```

Windows (kubectl only finds `.exe` plugins):
```powershell
pip install pyinstaller
pyinstaller --onefile scripts\kubectl-itl.py --name kubectl-itl
Copy-Item .\dist\kubectl-itl.exe "$HOME\.kubectl\plugins\"
kubectl itl --help
```

## 📊 Architecture Overview

```
┌──────────┐
│   User   │
└────┬─────┘
     │ itlc login
     ▼
┌──────────┐     ┌──────────┐
│ Browser  │────▶│ Keycloak │
└────┬─────┘     └────┬─────┘
     │ Authenticate     │
     │◀─────────────────┘
     │ Token
     ▼
┌──────────┐
│   ITLC   │
│  Cache   │
└────┬─────┘
     │ itlc get-token
     ▼
┌──────────┐
│   API    │
│  Server  │
└──────────┘
```

## 🆘 Troubleshooting

### Installation Issues
```bash
# Upgrade pip
python -m pip install --upgrade pip

# Install with verbose
pip install -v itlc

# Check version
itlc --version
```

### Login Issues
```bash
# Try device code flow (headless)
itlc login --device
```

### Token Issues
```bash
# Inspect the login session's token without putting it on the command line
itlc get-token --resource controlplane --output=token | itlc inspect --token-stdin --decode

# Validate it (the token is read from stdin)
itlc get-token --resource controlplane --output=token | itlc introspect --token-stdin --client-id=<id> --client-secret-file <path>

# Refresh token
itlc logout
itlc login
```

## 📖 Related Documentation

- [Installation Guide](INSTALLATION.md) - Complete installation
- [Authentication](../authentication/) - Login methods
- [Kubernetes](../kubernetes/) - K8s integration
- [PIM](../pim/) - Privilege elevation

## 🔗 External Resources

- [Keycloak Documentation](https://www.keycloak.org/documentation)
- [OIDC Specification](https://openid.net/specs/openid-connect-core-1_0.html)
- [Kubernetes OIDC](https://kubernetes.io/docs/reference/access-authn-authz/authentication/#openid-connect-tokens)
