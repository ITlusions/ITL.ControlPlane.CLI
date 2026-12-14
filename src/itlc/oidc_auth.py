#!/usr/bin/env python3
"""
Kubernetes Credential Exec Plugin for OIDC Authentication

This module implements the Kubernetes credential exec protocol
(client.authentication.k8s.io/v1beta1)
to provide OIDC tokens for kubectl authentication without requiring the kubelogin binary.

Usage in kubeconfig:
    users:
      - name: oidc-user
        user:
          exec:
            apiVersion: client.authentication.k8s.io/v1beta1
            command: python
            args:
              - -m
              - itlc.oidc_auth
"""

import contextlib
import json
import os
import sys

from itl_controlplane_sdk.auth import client as auth_client

KUBE_SCOPE = "kubernetes.access"


def get_oidc_token():
    """Return (id_token, expiry) from the kubernetes.access session, logging in first if needed."""
    found = auth_client.token_with_expiry(KUBE_SCOPE, "id")
    if found is None:
        # kubectl reads stdout as JSON, so the SDK's login prompt is routed to stderr.
        with contextlib.redirect_stdout(sys.stderr):
            auth_client.login(KUBE_SCOPE)
        found = auth_client.token_with_expiry(KUBE_SCOPE, "id")
    return found

def output_credential(token, expiry):
    """Output credential in ExecCredential format."""
    
    # Convert expiry to RFC3339 format
    from datetime import datetime, timezone
    expiry_time = datetime.fromtimestamp(expiry, tz=timezone.utc).isoformat()
    
    credential = {
        "apiVersion": "client.authentication.k8s.io/v1beta1",
        "kind": "ExecCredential",
        "status": {
            "token": token,
            "expirationTimestamp": expiry_time
        }
    }
    
    print(json.dumps(credential))


def main():
    """Main entry point for credential exec plugin."""
    try:
        # kubectl sets KUBECTL_EXEC_INTERACTIVE_MODE to Never, IfAvailable or Always. Always means
        # kubectl will always attach stdin, which this plugin does not read, so it is accepted too.
        # Never (or unset) is refused.
        interactive = os.environ.get('KUBECTL_EXEC_INTERACTIVE_MODE') in ('IfAvailable', 'Always')
        
        if not interactive:
            print("Error: This credential plugin requires interactive mode", file=sys.stderr)
            sys.exit(1)
        
        # Get OIDC token
        token, expiry = get_oidc_token()
        
        # Output credential
        output_credential(token, expiry)
        
    except Exception as e:
        print(f"FAIL: Authentication failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
