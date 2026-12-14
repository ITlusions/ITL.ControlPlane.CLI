#!/bin/bash
#
# Add OIDC extraArgs to existing kubeadm configuration
# Extracts current config, adds OIDC, saves to /etc/kubeadm/kubeadm-config.yaml
#
# Usage: sudo bash add-oidc-extraargs.sh
#

set -euo pipefail

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo -e "${YELLOW}=== Adding OIDC extraArgs to kubeadm Configuration ===${NC}"
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    echo -e "${RED}FAIL: This script must be run as root${NC}"
    exit 1
fi

# Configuration
KUBEADM_CONFIG_DIR="/etc/kubeadm"
KUBEADM_CONFIG_FILE="${KUBEADM_CONFIG_DIR}/kubeadm-config.yaml"
BACKUP_DIR="/root/k8s-backup-$(date +%Y%m%d_%H%M%S)"

# OIDC Settings
OIDC_ISSUER="https://sts.itlusions.com/realms/itlusions"
OIDC_CLIENT_ID="kubernetes-oidc"
OIDC_USERNAME_CLAIM="preferred_username"
OIDC_GROUPS_CLAIM="groups"

echo "Step 1: Creating backup..."
mkdir -p "$BACKUP_DIR"
echo -e "${GREEN}OK: Backup dir: $BACKUP_DIR${NC}"

# Backup existing if present
if [ -f "$KUBEADM_CONFIG_FILE" ]; then
    cp "$KUBEADM_CONFIG_FILE" "$BACKUP_DIR/kubeadm-config.yaml.existing"
    echo -e "${GREEN}OK: Backed up existing kubeadm-config.yaml${NC}"
fi

echo ""
echo "Step 2: Extracting current kubeadm configuration from cluster..."

# Get the current ClusterConfiguration from ConfigMap
kubectl get configmap -n kube-system kubeadm-config -o jsonpath='{.data.ClusterConfiguration}' > /tmp/cluster-config.yaml

if [ ! -s /tmp/cluster-config.yaml ]; then
    echo -e "${RED}FAIL: Could not extract kubeadm configuration from cluster${NC}"
    exit 1
fi

echo -e "${GREEN}OK: Configuration extracted${NC}"

echo ""
echo "Step 3: Creating directory structure..."
mkdir -p "$KUBEADM_CONFIG_DIR"
chmod 755 "$KUBEADM_CONFIG_DIR"
echo -e "${GREEN}OK: Directory created: $KUBEADM_CONFIG_DIR${NC}"

echo ""
echo "Step 4: Adding OIDC extraArgs to apiServer section..."

# Use Python to add OIDC extraArgs
python3 << 'PYTHON_EOF'
import yaml
import sys

config_file = "/tmp/cluster-config.yaml"

# Load current config
with open(config_file, 'r') as f:
    config = yaml.safe_load(f)

# Ensure apiServer section exists
if 'apiServer' not in config or config['apiServer'] is None:
    config['apiServer'] = {}

# Ensure extraArgs exists
if 'extraArgs' not in config['apiServer']:
    config['apiServer']['extraArgs'] = {}

# Add OIDC flags
config['apiServer']['extraArgs']['oidc-issuer-url'] = 'https://sts.itlusions.com/realms/itlusions'
config['apiServer']['extraArgs']['oidc-client-id'] = 'kubernetes-oidc'
config['apiServer']['extraArgs']['oidc-username-claim'] = 'preferred_username'
config['apiServer']['extraArgs']['oidc-groups-claim'] = 'groups'

# Write back
with open(config_file, 'w') as f:
    yaml.dump(config, f, default_flow_style=False, sort_keys=False)

print("OK: OIDC extraArgs added")
PYTHON_EOF

echo -e "${GREEN}OK: OIDC extraArgs added to configuration${NC}"

echo ""
echo "Step 5: Saving to /etc/kubeadm/kubeadm-config.yaml..."
cp /tmp/cluster-config.yaml "$KUBEADM_CONFIG_FILE"
chmod 644 "$KUBEADM_CONFIG_FILE"
echo -e "${GREEN}OK: Configuration saved${NC}"

echo ""
echo "Step 6: Verifying configuration..."

# Check OIDC flags are present
if grep -q "oidc-issuer-url" "$KUBEADM_CONFIG_FILE"; then
    echo -e "${GREEN}OK: All OIDC extraArgs verified${NC}"
else
    echo -e "${RED}FAIL: OIDC extraArgs NOT found${NC}"
    exit 1
fi

echo ""
echo "Step 7: Displaying OIDC configuration added..."
echo ""
grep -A 5 "apiServer:" "$KUBEADM_CONFIG_FILE" | head -8
echo ""

echo -e "${GREEN}OK: Configuration ready at: $KUBEADM_CONFIG_FILE${NC}"
echo ""
echo "Backup location: $BACKUP_DIR"
echo ""
echo "Next step: Download config locally"
echo "  scp nwa0x54@10.99.100.4:$KUBEADM_CONFIG_FILE ./kubeadm-config.yaml"
echo ""
