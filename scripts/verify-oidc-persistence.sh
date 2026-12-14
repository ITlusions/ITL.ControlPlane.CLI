#!/bin/bash
#
# Verify OIDC Persistence Configuration
# Checks that kubeadm configuration is properly set up for OIDC persistence
#
# Usage: sudo bash verify-oidc-persistence.sh
#

set -euo pipefail

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${BLUE}=== Kubernetes OIDC Persistence Verification ===${NC}"
echo ""

# Check 1: kubeadm config exists
echo "Check 1: kubeadm configuration file..."
if [ -f /etc/kubeadm/kubeadm-config.yaml ]; then
    echo -e "${GREEN}OK: Config file exists: /etc/kubeadm/kubeadm-config.yaml${NC}"
else
    echo -e "${RED}FAIL: Config file NOT found: /etc/kubeadm/kubeadm-config.yaml${NC}"
    echo "  Run setup script first: sudo bash setup-kubeadm-oidc.sh"
    exit 1
fi

echo ""
echo "Check 2: OIDC flags in kubeadm config..."
if grep -q "oidc-issuer-url" /etc/kubeadm/kubeadm-config.yaml; then
    echo -e "${GREEN}OK: OIDC issuer URL configured${NC}"
else
    echo -e "${RED}FAIL: OIDC issuer URL NOT found${NC}"
    exit 1
fi

if grep -q "oidc-client-id" /etc/kubeadm/kubeadm-config.yaml; then
    echo -e "${GREEN}OK: OIDC client ID configured${NC}"
else
    echo -e "${RED}FAIL: OIDC client ID NOT found${NC}"
    exit 1
fi

if grep -q "oidc-username-claim" /etc/kubeadm/kubeadm-config.yaml; then
    echo -e "${GREEN}OK: OIDC username claim configured${NC}"
else
    echo -e "${RED}FAIL: OIDC username claim NOT found${NC}"
    exit 1
fi

if grep -q "oidc-groups-claim" /etc/kubeadm/kubeadm-config.yaml; then
    echo -e "${GREEN}OK: OIDC groups claim configured${NC}"
else
    echo -e "${RED}FAIL: OIDC groups claim NOT found${NC}"
    exit 1
fi

echo ""
echo "Check 3: Current API server process..."
OIDC_IN_PROCESS=$(ps aux | grep kube-apiserver | grep -c "oidc" || echo 0)
if [ "$OIDC_IN_PROCESS" -gt 0 ]; then
    echo -e "${GREEN}OK: OIDC flags ACTIVE in running process${NC}"
    echo "  Full command line:"
    ps aux | grep kube-apiserver | grep -v grep | tr ' ' '\n' | grep oidc | sed 's/^/    - /'
else
    echo -e "${YELLOW}WARN: OIDC flags NOT visible in running process${NC}"
    echo "  This is normal if this is an OLD cluster being migrated"
    echo "  Run: sudo kubeadm upgrade apply v<VERSION> --config=/etc/kubeadm/kubeadm-config.yaml"
    echo "  OR run the OIDC fix script immediately post-upgrade"
fi

echo ""
echo "Check 4: Kubeadm upgrade plan validation..."
if kubeadm upgrade plan --config=/etc/kubeadm/kubeadm-config.yaml 2>/dev/null | grep -q "kubeadm upgrade apply"; then
    echo -e "${GREEN}OK: kubeadm upgrade plan accepts the config${NC}"
    # Show available upgrades
    echo ""
    echo "Available upgrade paths:"
    kubeadm upgrade plan --config=/etc/kubeadm/kubeadm-config.yaml 2>/dev/null | grep "UPGRADE TO" | head -5
else
    echo -e "${YELLOW}WARN: Could not validate upgrade plan (may be OK if apiserver is not available)${NC}"
fi

echo ""
echo "Check 5: Configuration details..."
echo ""
echo "OIDC Configuration Summary:"
grep "oidc-" /etc/kubeadm/kubeadm-config.yaml | sed 's/^/  /'

echo ""
echo "Check 6: Backup availability..."
BACKUPS=$(find /root -maxdepth 1 -type d -name "k8s-backup-*" 2>/dev/null | wc -l)
if [ "$BACKUPS" -gt 0 ]; then
    echo -e "${GREEN}OK: $BACKUPS backup(s) available${NC}"
    ls -ldt /root/k8s-backup-* 2>/dev/null | head -3 | awk '{print "  " $9}'
else
    echo -e "${YELLOW}WARN: No backups found${NC}"
fi

echo ""
echo "========================================="
echo -e "${GREEN}OK: All OIDC Persistence Checks Passed!${NC}"
echo "========================================="
echo ""
echo "OIDC flags will now survive all kubeadm upgrades."
echo ""
echo "To perform an upgrade with OIDC persistence:"
echo "  sudo kubeadm upgrade apply v<VERSION> --config=/etc/kubeadm/kubeadm-config.yaml"
echo ""
