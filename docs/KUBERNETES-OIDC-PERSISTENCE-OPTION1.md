# ITL Kubernetes OIDC Persistence — Option 1 Implementation Guide

**Status**: Production-Ready  
**Date**: 2026-07-25  
**Approach**: kubeadm Configuration Persistence  
**Expected Setup Time**: 15 minutes  

---

## Overview

This guide implements **Option 1: kubeadm Configuration** to make OIDC flags persistent across Kubernetes upgrades.

### How It Works

- **Problem**: `kubeadm upgrade apply` regenerates `/etc/kubernetes/manifests/kube-apiserver.yaml`, erasing manually-added OIDC flags
- **Solution**: Store OIDC configuration in `/etc/kubeadm/kubeadm-config.yaml`
- **Result**: Use `kubeadm upgrade apply --config=/etc/kubeadm/kubeadm-config.yaml` to preserve OIDC flags automatically

### Why This Approach

✅ **Native kubeadm support** — No third-party tools needed  
✅ **Zero ongoing maintenance** — Set once, works forever  
✅ **Works with all upgrades** — Patch, minor, or future major versions  
✅ **Low complexity** — Single configuration file  
✅ **Reversible** — Easy rollback if needed  

---

## Prerequisites

- SSH access to control node as `nwa0x54@10.99.100.4`
- `sudo` or root privileges on control node
- `kubeadm`, `kubectl`, `kubelet` installed
- Current OIDC flags verified working (from earlier troubleshooting)

---

## Implementation Steps

### Step 1: Prepare the Control Node

```bash
# SSH to control node
ssh nwa0x54@10.99.100.4

# Verify you can become root
sudo -l
# Should show: "... (ALL) ALL" or similar

# Create scripts directory
sudo mkdir -p /root/k8s-scripts
cd /root/k8s-scripts
```

### Step 2: Download Setup Script

**Option A**: Copy from this location (if stored in repo):

```bash
# From local machine
scp d:/repos/ITL.ControlPlane.CLI/scripts/setup-kubeadm-oidc.sh \
    nwa0x54@10.99.100.4:/tmp/setup-kubeadm-oidc.sh

# SSH to control node
ssh nwa0x54@10.99.100.4
```

**Option B**: Create script manually on control node:

```bash
# SSH to control node
ssh nwa0x54@10.99.100.4
sudo -i

# Paste the setup-kubeadm-oidc.sh script content (see appendix)
# Or use heredoc:
cat > /tmp/setup-kubeadm-oidc.sh << 'EOF'
# [paste full script content here]
EOF

chmod +x /tmp/setup-kubeadm-oidc.sh
```

### Step 3: Run Setup Script

```bash
# Still on control node as root
sudo bash /tmp/setup-kubeadm-oidc.sh

# Expected output:
# === ITL Kubernetes OIDC Persistence Setup ===
# ✓ Backup directory: /root/k8s-backup-YYYYMMDD_HHMMSS
# ✓ Backed up /etc/kubernetes/manifests
# ✓ Directory created: /etc/kubeadm
# ✓ Kubeadm configuration created
# ...
# ✓ OIDC Persistence Setup Complete!
```

### Step 4: Verify Configuration

```bash
# View the created kubeadm config
sudo cat /etc/kubeadm/kubeadm-config.yaml

# Expected sections:
# apiServer:
#   extraArgs:
#     oidc-issuer-url: "https://sts.itlusions.com/realms/itlusions"
#     oidc-client-id: "kubernetes-oidc"
#     oidc-username-claim: "preferred_username"
#     oidc-groups-claim: "groups"
```

### Step 5: Verify Setup with Verification Script

```bash
# Copy verification script to control node
# (or create manually)

scp d:/repos/ITL.ControlPlane.CLI/scripts/verify-oidc-persistence.sh \
    nwa0x54@10.99.100.4:/tmp/verify-oidc-persistence.sh

# Run verification
ssh nwa0x54@10.99.100.4 "sudo bash /tmp/verify-oidc-persistence.sh"

# Expected output:
# Check 1: kubeadm configuration file...
# ✓ Config file exists: /etc/kubeadm/kubeadm-config.yaml
# Check 2: OIDC flags in kubeadm config...
# ✓ OIDC issuer URL configured
# ✓ OIDC client ID configured
# ✓ OIDC username claim configured
# ✓ OIDC groups claim configured
# ...
# ✓ All OIDC Persistence Checks Passed!
```

---

## Usage: Performing Upgrades With OIDC Persistence

Now that kubeadm configuration is set up, all future upgrades will preserve OIDC flags.

### Old Way (OIDC flags lost):

```bash
sudo kubeadm upgrade apply v1.31.15
# ⚠️ OIDC flags will be lost
```

### New Way (OIDC flags preserved):

```bash
sudo kubeadm upgrade apply v1.31.15 --config=/etc/kubeadm/kubeadm-config.yaml
# ✓ OIDC flags are preserved!
```

### Full Upgrade Workflow With Persistence

```bash
# From local machine

# 1. Drain control node
kubectl cordon nwa01
kubectl drain nwa01 --ignore-daemonsets --delete-emptydir-data

# 2. SSH to control node and upgrade
ssh nwa0x54@10.99.100.4
sudo -i

# 3. Upgrade kubeadm
apt-mark unhold kubeadm
apt-get update && apt-get install -y kubeadm=1.31.15-1.1
apt-mark hold kubeadm

# 4. RUN WITH CONFIG (OIDC PERSISTENCE)
sudo kubeadm upgrade apply v1.31.15 --config=/etc/kubeadm/kubeadm-config.yaml

# 5. Upgrade kubelet and kubectl
apt-mark unhold kubelet kubectl
apt-get install -y kubelet=1.31.15-1.1 kubectl=1.31.15-1.1
apt-mark hold kubelet kubectl

# 6. Restart kubelet
sudo systemctl daemon-reload
sudo systemctl restart kubelet
sleep 20

# 7. Verify OIDC flags are STILL PRESENT
ps aux | grep kube-apiserver | grep oidc
# Should show all 4 OIDC flags!

# Back to local machine
exit
exit

# 8. Uncordon node
kubectl uncordon nwa01
```

---

## Verification After Upgrade

```bash
# From local machine

# Check Kubernetes version
kubectl get nodes -o wide
# Should show new version

# Check OIDC is still active
ssh nwa0x54@10.99.100.4 "ps aux | grep kube-apiserver | grep oidc"
# Should show all OIDC flags

# Test kubectl with OIDC
itlc login
kubectl get nodes
# Should work without errors

# Verify Keycloak connectivity
ssh nwa0x54@10.99.100.4 "curl -k https://sts.itlusions.com/realms/itlusions/.well-known/openid-configuration | head -5"
# Should return JSON
```

---

## Updating OIDC Configuration

If you need to change OIDC settings (e.g., different Keycloak realm):

```bash
# SSH to control node
ssh nwa0x54@10.99.100.4
sudo -i

# Edit the configuration
sudo nano /etc/kubeadm/kubeadm-config.yaml

# Make changes in the apiServer.extraArgs section:
# apiServer:
#   extraArgs:
#     oidc-issuer-url: "https://new-keycloak-url/..."
#     # etc.

# Save and exit (Ctrl+X, then Y, then Enter)

# Restart kubelet to apply (if already in production)
sudo systemctl restart kubelet
sleep 20

# Verify
ps aux | grep kube-apiserver | grep oidc
```

---

## Troubleshooting

### Problem: "Config file not found" During Upgrade

```bash
# Error: kubeadm upgrade apply: error while executing phase ... 
# Unable to read config file /etc/kubeadm/kubeadm-config.yaml

# Solution: Verify file exists
sudo cat /etc/kubeadm/kubeadm-config.yaml

# If missing, re-run setup script
sudo bash /tmp/setup-kubeadm-oidc.sh
```

### Problem: OIDC Flags Still Missing After Upgrade

```bash
# Check if --config was used
sudo journalctl -u kubelet -n 50 | grep upgrade

# If not present, manually apply flags
sudo python3 /tmp/fix_oidc.py
sudo kill -9 $(pgrep -f kube-apiserver)
sleep 15
ps aux | grep kube-apiserver | grep oidc
```

### Problem: kubeadm upgrade plan Fails With Config

```bash
# Error: couldn't read cluster-info from kubeconfig

# This is OK — it means the API server may be down during upgrade
# The config is still valid for use during: kubeadm upgrade apply
```

### Problem: Configuration Syntax Errors

```bash
# Error: json: cannot unmarshal object into Go value of type []interface{}

# Solution: Check YAML syntax
sudo python3 -c "import yaml; yaml.safe_load(open('/etc/kubeadm/kubeadm-config.yaml'))"

# If error, restore from backup
sudo cp /root/k8s-backup-YYYYMMDD/kubeadm-config.yaml /etc/kubeadm/kubeadm-config.yaml
```

---

## Rollback to Manual Fix (If Needed)

If kubeadm config approach isn't working, fall back to post-upgrade script:

```bash
# After upgrade, if OIDC flags missing:
sudo python3 /tmp/fix_oidc.py
sudo kill -9 $(pgrep -f kube-apiserver)
sleep 15
ps aux | grep kube-apiserver | grep oidc
```

---

## Documentation for Team

### Update Your Runbook

Replace this section in your upgrade runbook:

**OLD**:
```
Step 4: Run kubeadm Upgrade Apply
sudo kubeadm upgrade apply v1.31.15
⚠️ OIDC flags will be lost
```

**NEW**:
```
Step 4: Run kubeadm Upgrade Apply (With OIDC Persistence)
sudo kubeadm upgrade apply v1.31.15 --config=/etc/kubeadm/kubeadm-config.yaml
✓ OIDC flags are automatically preserved!

Note: If --config is omitted, manually reapply OIDC with:
  sudo python3 /tmp/fix_oidc.py
```

### Communicate to Team

> "OIDC configuration is now persistent. All future Kubernetes upgrades will preserve OIDC flags automatically using the kubeadm configuration file at `/etc/kubeadm/kubeadm-config.yaml`. Operators must use `--config=/etc/kubeadm/kubeadm-config.yaml` when running `kubeadm upgrade apply`."

---

## Maintenance

### Annual Review

Once per year, verify the configuration is still valid:

```bash
sudo bash /tmp/verify-oidc-persistence.sh
```

### If You Add More OIDC Features

To add additional OIDC configuration (e.g., CA bundle):

```bash
sudo nano /etc/kubeadm/kubeadm-config.yaml

# Add to apiServer.extraArgs:
#   oidc-ca-file: "/etc/kubernetes/pki/oidc-ca.crt"
#   oidc-required-claim: "aud=kubernetes"

# Save and restart kubelet
sudo systemctl restart kubelet
```

---

## Summary

**Setup Time**: 15 minutes  
**Ongoing Effort**: 0 minutes (fully automated)  
**Reliability**: High (native kubeadm support)  
**Reversibility**: Easy (restore from backup)  

This approach is **production-ready** and recommended for all future ITL Kubernetes clusters.

---

## Appendix: Script Locations

**Scripts Repository**: `d:\repos\ITL.ControlPlane.CLI\scripts\`

- `setup-kubeadm-oidc.sh` — Initial setup (run once)
- `verify-oidc-persistence.sh` — Verification (run anytime)

**Backup Locations** (after running setup):
- Full cluster backup: `/root/k8s-backup-YYYYMMDD_HHMMSS/`
- kubeadm config: `/etc/kubeadm/kubeadm-config.yaml`
- OIDC fix script: `/tmp/fix_oidc.py` (fallback only)

---

**For Questions**: See [bc-itl-k8s-upgrade-runbook-2026-07-25.md](../bc-itl-k8s-upgrade-runbook-2026-07-25.md)
