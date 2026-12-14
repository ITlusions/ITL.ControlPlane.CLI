# ITL Core Resources Management

The ITLC CLI provides comprehensive CRUD operations for Core Provider resources via the API Gateway.

## Overview

The Core Provider (`ITL.Core`) manages foundational infrastructure resources:
- **Tenants** - Multi-tenant organization boundaries
- **Subscriptions** - Billing and resource containers
- **Resource Groups** - Logical grouping of resources
- **Management Groups** - Hierarchical organization structure for subscriptions
- **Locations** - Azure-compatible datacenter regions

All commands communicate with the API Gateway, which routes requests to the Core Provider following ARM-style URL patterns.

## Prerequisites

1. **API Gateway Running**: Ensure the ITL Control Plane API Gateway is accessible
2. **Authentication**: Log in once with `itlc login`. Resource commands use that login session (stored in the OS keyring). Scripts that cannot use the session pass a token on stdin with `--token-stdin` (see [Authentication](#authentication)).
3. **Environment Variables**:
   ```bash
   export CONTROLPLANE_API_URL="http://localhost:8080"  # or production URL
   ```
   No variable or flag carries an access token or client secret. There is no `--token` option and no `CONTROLPLANE_TOKEN`.

## Tenant Management

Tenants represent the highest level of organization hierarchy.

### Create Tenant
```bash
# Basic tenant
itlc tenant create my-tenant

# With domain and tags
itlc tenant create acme-corp \
    --display-name "ACME Corporation" \
    --domain acme.com \
    --location westeurope \
    --tag environment=production \
    --tag owner=platform-team

# Output as JSON
itlc tenant create my-tenant --output json

# Get tenant ID only
itlc tenant create my-tenant --output id
```

### List Tenants
```bash
# Table format (default)
itlc tenant list

# JSON format
itlc tenant list --output json
```

### Get Tenant Details
```bash
# JSON output (default)
itlc tenant get tenant-001

# Table output
itlc tenant get tenant-001 --output table
```

### Delete Tenant
```bash
# With confirmation prompt
itlc tenant delete tenant-001

# Skip confirmation
itlc tenant delete tenant-001 --yes
```

## Subscription Management

Subscriptions are billing and resource containers within a tenant.

### Create Subscription
```bash
# Basic subscription
itlc subscription create my-subscription

# With tenant parent
itlc subscription create prod-subscription \
    --display-name "Production Subscription" \
    --tenant-id tenant-001 \
    --state Enabled \
    --location westeurope \
    --tag costcenter=engineering

# States: Enabled, Disabled, Deleted
itlc subscription create test-sub --state Disabled
```

### List Subscriptions
```bash
# All subscriptions
itlc subscription list

# Filter by tenant
itlc subscription list --tenant-id tenant-001

# JSON output
itlc subscription list --output json
```

### Get Subscription Details
```bash
itlc subscription get sub-001
itlc subscription get sub-001 --output table
```

### Delete Subscription
```bash
itlc subscription delete sub-001
itlc subscription delete sub-001 --yes
```

## Resource Group Management

Resource groups provide logical grouping of resources within a subscription.

### Create Resource Group
```bash
# Basic resource group
itlc resourcegroup create my-rg sub-001 --location westeurope

# With managed-by and tags
itlc resourcegroup create app-rg sub-prod-001 \
    --location westeurope \
    --managed-by /subscriptions/sub-001/providers/ITL.Solutions/applications/myapp \
    --tag app=webserver \
    --tag tier=frontend

# Output ID for scripting
RG_ID=$(itlc resourcegroup create my-rg sub-001 --location westeurope --output id)
echo "Created: $RG_ID"
```

### List Resource Groups
```bash
# All resource groups
itlc resourcegroup list

# Filter by subscription
itlc resourcegroup list --subscription-id sub-001

# JSON output
itlc resourcegroup list --subscription-id sub-001 --output json
```

### Get Resource Group Details
```bash
itlc resourcegroup get sub-001 my-rg
itlc resourcegroup get sub-001 my-rg --output table
```

### Delete Resource Group
```bash
itlc resourcegroup delete sub-001 my-rg
itlc resourcegroup delete sub-001 my-rg --yes
```

## Location Management

Locations represent Azure-compatible datacenter regions.

### Create Location
```bash
# Basic location
itlc location create my-datacenter

# With region and coordinates
itlc location create itl-amsterdam \
    --display-name "ITL Amsterdam" \
    --region "Netherlands" \
    --location-type Region \
    --latitude 52.3676 \
    --longitude 4.9041

# Location types: Region, EdgeZone, DataCenter
itlc location create edge-site-01 \
    --display-name "Edge Site 01" \
    --location-type EdgeZone
```

### List Locations
```bash
# Table format
itlc location list

# JSON format
itlc location list --output json
```

### Get Location Details
```bash
itlc location get westeurope
itlc location get eastus --output table
```

### Delete Location
```bash
# With confirmation prompt
itlc location delete my-datacenter

# Skip confirmation
itlc location delete my-datacenter --yes
```

## Management Group Management

Management groups provide hierarchical organization for subscriptions.

### Create Management Group
```bash
# Basic management group
itlc managementgroup create platform-mg

# With display name and parent
itlc managementgroup create production-mg \
    --display-name "Production" \
    --parent-id platform-mg \
    --tenant-id tenant-001

# Nested hierarchy
itlc managementgroup create root-mg --display-name "Root"
itlc managementgroup create platform-mg --display-name "Platform" --parent-id root-mg
itlc managementgroup create workloads-mg --display-name "Workloads" --parent-id root-mg
```

### List Management Groups
```bash
# Table format
itlc managementgroup list

# JSON format
itlc managementgroup list --output json
```

### Get Management Group Details
```bash
# JSON output (default)
itlc managementgroup get platform-mg

# Table output
itlc managementgroup get platform-mg --output table
```

### Delete Management Group
```bash
# With confirmation prompt
itlc managementgroup delete platform-mg

# Skip confirmation
itlc managementgroup delete platform-mg --yes
```

## Authentication

### Using Interactive Login
```bash
# Login interactively (stored in the OS keyring)
itlc login

# Commands use the login session automatically
itlc tenant list
```

### Using a Service Account in Scripts
Service account credentials are not passed as arguments or environment variables. Keep the client secret in a file that only the script user can read, and pass it with `--client-secret-file` (or pipe it with `--client-secret-stdin`). `get-token` prints the token on stdout, so pipe it into a resource command with `--token-stdin`:

```bash
# Get a token from a secret file and use it for one command
itlc get-token --client-id my-app --client-secret-file ~/.itl/my-app.secret --output token \
    | itlc tenant list --token-stdin

# Or pipe the secret in from stdin
cat ~/.itl/my-app.secret | itlc get-token --client-id my-app --client-secret-stdin --output token \
    | itlc tenant list --token-stdin
```

Omit both secret options to be prompted for the secret with hidden input (only when running in a terminal).

### Using Environment Variables
```bash
# Set once (API URL only; tokens and secrets are never read from the environment)
export CONTROLPLANE_API_URL="https://api.itlusions.com"

# Run commands without flags; they use the itlc login session
itlc tenant create my-tenant
itlc subscription list
```

## Complete Workflow Example

```bash
# 1. Setup environment (run once: itlc login)
export CONTROLPLANE_API_URL="http://localhost:8080"

# 2. Create tenant
TENANT_ID=$(itlc tenant create acme-corp \
    --display-name "ACME Corporation" \
    --domain acme.com \
    --output id)
echo "Created tenant: $TENANT_ID"

# 3. Create subscription
SUB_ID=$(itlc subscription create prod-sub \
    --display-name "Production Subscription" \
    --tenant-id $TENANT_ID \
    --state Enabled \
    --output id)
echo "Created subscription: $SUB_ID"

# 4. Create resource group
RG_ID=$(itlc resourcegroup create app-rg $SUB_ID \
    --location westeurope \
    --tag environment=production \
    --output id)
echo "Created resource group: $RG_ID"

# 5. Create management group hierarchy
MG_ROOT=$(itlc managementgroup create root-mg \
    --display-name "Organization Root" \
    --output id)
echo "Created root management group: $MG_ROOT"

MG_PLATFORM=$(itlc managementgroup create platform-mg \
    --display-name "Platform" \
    --parent-id root-mg \
    --output id)
echo "Created platform management group: $MG_PLATFORM"

# 6. List all resources
echo "=== Tenants ==="
itlc tenant list

echo "=== Subscriptions ==="
itlc subscription list --tenant-id $TENANT_ID

echo "=== Resource Groups ==="
itlc resourcegroup list --subscription-id $SUB_ID

echo "=== Management Groups ==="
itlc managementgroup list

echo "=== Available Locations ==="
itlc location list
```

## API Gateway Endpoints

The CLI uses ARM-style endpoints via the API Gateway:

```
# Tenants (global scope)
PUT    /providers/ITL.Core/tenants/{name}
GET    /providers/ITL.Core/tenants
GET    /providers/ITL.Core/tenants/{name}
DELETE /providers/ITL.Core/tenants/{name}

# Subscriptions (tenant scope)
PUT    /providers/ITL.Core/subscriptions/{name}
GET    /providers/ITL.Core/subscriptions?tenantId={id}
GET    /providers/ITL.Core/subscriptions/{name}
DELETE /providers/ITL.Core/subscriptions/{name}

# Resource Groups (subscription scope)
PUT    /subscriptions/{id}/resourceGroups/{name}
GET    /subscriptions/{id}/resourceGroups
GET    /subscriptions/{id}/resourceGroups/{name}
DELETE /subscriptions/{id}/resourceGroups/{name}

# Management Groups (global scope)
PUT    /providers/ITL.Core/managementGroups/{name}
GET    /providers/ITL.Core/managementGroups
GET    /providers/ITL.Core/managementGroups/{name}
DELETE /providers/ITL.Core/managementGroups/{name}

# Locations (global scope)
PUT    /providers/ITL.Core/locations/{name}
GET    /providers/ITL.Core/locations
GET    /providers/ITL.Core/locations/{name}
DELETE /providers/ITL.Core/locations/{name}
```

## Error Handling

The CLI provides clear error messages:

```bash
# Resource not found
$ itlc tenant get nonexistent
✗ Tenant 'nonexistent' not found

# Missing authentication
$ itlc tenant list
✗ Failed to list tenants
  - Check you are logged in (`itlc whoami`; log in with `itlc login`)
  - Verify API Gateway URL is correct

# Network error
$ itlc --api-url http://invalid tenant list
✗ Failed to list tenants
  - Verify API Gateway is running
  - Check firewall/network connectivity
```

## Output Formats

### JSON Output
```bash
itlc tenant list --output json
```
```json
{
  "value": [
    {
      "id": "/providers/ITL.Core/tenants/acme-corp",
      "name": "acme-corp",
      "type": "ITL.Core/tenants",
      "location": "westeurope",
      "properties": {
        "displayName": "ACME Corporation",
        "domain": "acme.com",
        "provisioningState": "Succeeded"
      },
      "tags": {
        "environment": "production"
      }
    }
  ]
}
```

### Table Output
```bash
itlc tenant list --output table
```
```
Found 2 tenant(s):

  • acme-corp (/providers/ITL.Core/tenants/acme-corp)
    Domain: acme.com
  • itl-corp (/providers/ITL.Core/tenants/itl-corp)
    Domain: itlusions.com
```

### ID Output (for scripting)
```bash
TENANT_ID=$(itlc tenant create my-tenant --output id)
echo $TENANT_ID
# /providers/ITL.Core/tenants/my-tenant
```

## Troubleshooting

### API Gateway Not Responding
```bash
# Check health
curl http://localhost:8080/health

# Verify API Gateway is running
docker ps | grep api-gateway

# Check logs
docker logs itl-api-gateway
```

### Authentication Failures
```bash
# Verify token is valid
itlc whoami

# Get fresh token
itlc login

# Test with a token from a service account (secret read from a file, token piped in)
itlc get-token --client-id admin --client-secret-file ~/.itl/admin.secret --output token \
    | itlc tenant list --token-stdin
```

### Resource Already Exists
```bash
# Check if resource exists
itlc tenant get my-tenant

# Use different name or delete first
itlc tenant delete my-tenant --yes
itlc tenant create my-tenant
```

## Integration with Other Tools

### Bash Scripts
```bash
#!/bin/bash
set -e

# Setup
export CONTROLPLANE_API_URL="http://localhost:8080"
SECRET_FILE="$HOME/.itl/admin.secret"   # readable only by the script user
get_token() {
    itlc get-token --client-id admin --client-secret-file "$SECRET_FILE" --output token
}

# Create resources (each command gets a fresh token from stdin)
TENANT=$(get_token | itlc tenant create demo-tenant --token-stdin --output id)
SUB=$(get_token | itlc subscription create demo-sub --tenant-id "$TENANT" --token-stdin --output id)
RG=$(get_token | itlc resourcegroup create demo-rg "$SUB" --location westeurope --token-stdin --output id)

echo "Created: $TENANT -> $SUB -> $RG"
```

### PowerShell Scripts
```powershell
# Setup
$env:CONTROLPLANE_API_URL = "http://localhost:8080"
$secretFile = "$HOME\.itl\admin.secret"   # readable only by the script user

# Create resources (each command gets a fresh token piped in with --token-stdin)
$tenant = itlc get-token --client-id admin --client-secret-file $secretFile --output token | itlc tenant create demo-tenant --token-stdin --output id
$sub = itlc get-token --client-id admin --client-secret-file $secretFile --output token | itlc subscription create demo-sub --tenant-id $tenant --token-stdin --output id
$rg = itlc get-token --client-id admin --client-secret-file $secretFile --output token | itlc resourcegroup create demo-rg $sub --location westeurope --token-stdin --output id

Write-Host "Created: $tenant -> $sub -> $rg"
```

### Python Integration
```python
import subprocess
import json
import os
from pathlib import Path

# Setup
os.environ['CONTROLPLANE_API_URL'] = 'http://localhost:8080'
secret = Path.home().joinpath('.itl', 'admin.secret').read_text(encoding='utf-8').strip()

def get_token():
    # The secret goes to stdin, never onto the command line
    return subprocess.run(
        ['itlc', 'get-token', '--client-id', 'admin', '--client-secret-stdin', '--output', 'token'],
        input=secret, capture_output=True, text=True, check=True,
    ).stdout.strip()

# Create tenant: the token goes to stdin via --token-stdin
result = subprocess.run(
    ['itlc', 'tenant', 'create', 'my-tenant', '--token-stdin', '--output', 'json'],
    input=get_token(), capture_output=True, text=True, check=True,
).stdout
tenant = json.loads(result)
print(f"Created tenant: {tenant['id']}")
```

## See Also

- [OIDC Setup Guide](OIDC_SETUP.md) - Authentication configuration
- [API Gateway Documentation](../../ITL.ControlPlane.Api/docs/) - API Gateway details
- [Core Provider Documentation](../../ITL.ControlPlane.ResourceProvider.Core/docs/) - Core Provider internals
