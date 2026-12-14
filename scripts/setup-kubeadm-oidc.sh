#!/bin/bash
#
# Setup Kubernetes OIDC Persistence via kubeadm Configuration
# This script configures kubeadm to preserve OIDC flags across upgrades
#
# Usage: sudo bash setup-kubeadm-oidc.sh
# 

set -euo pipefail

echo "=== ITL Kubernetes OIDC Persistence Setup ==="
echo "This script will:"
echo "  1. Backup current cluster configuration"
echo "  2. Create/update /etc/kubeadm/kubeadm-config.yaml with OIDC"
echo "  3. Verify configuration is valid"
echo ""

# Colors for output
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    echo -e "${RED}FAIL: This script must be run as root (use: sudo bash setup-kubeadm-oidc.sh)${NC}"
    exit 1
fi

# Configuration
KUBEADM_CONFIG_DIR="/etc/kubeadm"
KUBEADM_CONFIG_FILE="${KUBEADM_CONFIG_DIR}/kubeadm-config.yaml"
BACKUP_DIR="/root/k8s-backup-$(date +%Y%m%d_%H%M%S)"

# OIDC Settings (customize if needed)
OIDC_ISSUER="https://sts.itlusions.com/realms/itlusions"
OIDC_CLIENT_ID="kubernetes-oidc"
OIDC_USERNAME_CLAIM="preferred_username"
OIDC_GROUPS_CLAIM="groups"

echo "Step 1: Creating backup directory..."
mkdir -p "$BACKUP_DIR"
echo -e "${GREEN}OK: Backup directory: $BACKUP_DIR${NC}"

echo ""
echo "Step 2: Backing up existing configurations..."

# Backup current manifests
if [ -d /etc/kubernetes/manifests ]; then
    cp -r /etc/kubernetes/manifests "$BACKUP_DIR/manifests"
    echo -e "${GREEN}OK: Backed up /etc/kubernetes/manifests${NC}"
fi

# Backup existing kubeadm config if present
if [ -f "$KUBEADM_CONFIG_FILE" ]; then
    cp "$KUBEADM_CONFIG_FILE" "$BACKUP_DIR/kubeadm-config.yaml.existing"
    echo -e "${GREEN}OK: Backed up existing $KUBEADM_CONFIG_FILE${NC}"
fi

# Backup current kube-apiserver manifest
if [ -f /etc/kubernetes/manifests/kube-apiserver.yaml ]; then
    cp /etc/kubernetes/manifests/kube-apiserver.yaml "$BACKUP_DIR/kube-apiserver.yaml.current"
    echo -e "${GREEN}OK: Backed up current kube-apiserver.yaml${NC}"
fi

echo ""
echo "Step 3: Extracting current cluster configuration..."

# Get current cluster info
CURRENT_CONFIG=$(kubeadm config view)
K8S_VERSION=$(echo "$CURRENT_CONFIG" | grep "kubernetesVersion:" | head -1 | awk '{print $2}')

echo -e "${GREEN}OK: Current Kubernetes version: $K8S_VERSION${NC}"

echo ""
echo "Step 4: Creating kubeadm configuration directory..."
mkdir -p "$KUBEADM_CONFIG_DIR"
chmod 755 "$KUBEADM_CONFIG_DIR"
echo -e "${GREEN}OK: Directory created: $KUBEADM_CONFIG_DIR${NC}"

echo ""
echo "Step 5: Creating kubeadm configuration with OIDC..."

# Create kubeadm config with OIDC
cat > "$KUBEADM_CONFIG_FILE" << KUBEADM_EOF
apiVersion: kubeadm.k8s.io/v1beta3
kind: ClusterConfiguration
kubernetesVersion: $K8S_VERSION
clusterName: kubernetes
etcd:
  local:
    dataDir: /var/lib/etcd
networking:
  dnsDomain: cluster.local
  serviceSubnet: 10.96.0.0/12
  podSubnet: 10.244.0.0/16
apiServer:
  timeoutForControlPlane: 4m0s
  extraArgs:
    oidc-issuer-url: "$OIDC_ISSUER"
    oidc-client-id: "$OIDC_CLIENT_ID"
    oidc-username-claim: "$OIDC_USERNAME_CLAIM"
    oidc-groups-claim: "$OIDC_GROUPS_CLAIM"
controllerManager: {}
scheduler: {}
---
apiVersion: kubeadm.k8s.io/v1beta3
kind: InitConfiguration
localAPIEndpoint:
  advertiseAddress: 10.99.100.4
  bindPort: 6443
nodeRegistration:
  criSocket: unix:///var/run/containerd/containerd.sock
  taints: []
KUBEADM_EOF

chmod 644 "$KUBEADM_CONFIG_FILE"
echo -e "${GREEN}OK: Kubeadm configuration created${NC}"

echo ""
echo "Step 6: Verifying kubeadm configuration..."

# Validate YAML syntax
if python3 -c "import yaml; yaml.safe_load(open('$KUBEADM_CONFIG_FILE'))" 2>/dev/null; then
    echo -e "${GREEN}OK: YAML syntax valid${NC}"
else
    echo -e "${RED}FAIL: YAML syntax invalid!${NC}"
    exit 1
fi

# Verify OIDC flags are present
if grep -q "oidc-issuer-url" "$KUBEADM_CONFIG_FILE"; then
    echo -e "${GREEN}OK: OIDC flags present in configuration${NC}"
else
    echo -e "${RED}FAIL: OIDC flags missing!${NC}"
    exit 1
fi

echo ""
echo "Step 7: Displaying OIDC configuration..."
echo ""
grep -A 4 "extraArgs:" "$KUBEADM_CONFIG_FILE"
echo ""

echo "Step 8: Testing kubeadm upgrade plan with config..."
# This validates the config without making changes
if kubeadm upgrade plan --config="$KUBEADM_CONFIG_FILE" 2>/dev/null | head -5; then
    echo -e "${GREEN}OK: Kubeadm config validated${NC}"
else
    echo -e "${YELLOW}WARN: Warning: Could not validate with upgrade plan, but config file is valid${NC}"
fi

echo ""
echo "Step 9: Storing backup reference..."
cat > "$KUBEADM_CONFIG_DIR/SETUP_DATE.txt" << EOF
Setup Date: $(date)
Backup Location: $BACKUP_DIR
Kubernetes Version: $K8S_VERSION
OIDC Issuer: $OIDC_ISSUER
OIDC Client ID: $OIDC_CLIENT_ID
EOF
echo -e "${GREEN}OK: Setup metadata saved${NC}"

echo ""
echo "========================================="
echo -e "${GREEN}OK: OIDC Persistence Setup Complete!${NC}"
echo "========================================="
echo ""
echo "Next Steps:"
echo "  1. Copy this script to your ops runbook:"
echo "     Location: /root/setup-kubeadm-oidc.sh"
echo ""
echo "  2. Update your upgrade runbook to use:"
echo "     sudo kubeadm upgrade apply v<NEW_VERSION> --config=$KUBEADM_CONFIG_FILE"
echo ""
echo "  3. For all future upgrades:"
echo "     - Replace <NEW_VERSION> with target version"
echo "     - OIDC flags will be preserved automatically"
echo ""
echo "  4. If you need to update OIDC settings:"
echo "     - Edit: $KUBEADM_CONFIG_FILE"
echo "     - Run: sudo systemctl restart kubelet"
echo ""
echo "Backup locations:"
echo "  - Full backup: $BACKUP_DIR"
echo "  - To restore: cp -r $BACKUP_DIR/* /etc/kubernetes/"
echo ""
echo "Verification commands:"
echo "  # Check OIDC flags in running API server:"
echo "  ps aux | grep kube-apiserver | grep oidc"
echo ""
echo "  # Check kubeadm config:"
echo "  cat $KUBEADM_CONFIG_FILE"
echo ""
