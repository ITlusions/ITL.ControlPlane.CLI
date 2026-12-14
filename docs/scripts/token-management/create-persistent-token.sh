#!/bin/bash
# Script to create a persistent service account token for automation
# Run this with your current OIDC context

echo "🔑 Creating persistent service account token..."

# Create a service account
kubectl create serviceaccount itl-automation-sa -n default

# Create a ClusterRoleBinding for the service account
kubectl create clusterrolebinding itl-automation-binding \
  --clusterrole=cluster-admin \
  --serviceaccount=default:itl-automation-sa

# Create a secret for the service account token (Kubernetes 1.24+)
cat <<EOF | kubectl apply -f -
apiVersion: v1
kind: Secret
metadata:
  name: itl-automation-token
  namespace: default
  annotations:
    kubernetes.io/service-account.name: itl-automation-sa
type: kubernetes.io/service-account-token
EOF

# Wait for token generation
echo "⏰ Waiting for token generation..."
sleep 5

# Extract the token and the cluster CA. The token is never printed and never put on a command line:
# it is written into a kubeconfig that only the current user can read.
TOKEN=$(kubectl get secret itl-automation-token -o jsonpath='{.data.token}' | base64 -d)
CA_CERT=$(kubectl get secret itl-automation-token -o jsonpath='{.data.ca\.crt}')

# Get cluster info
CLUSTER_URL=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')

KUBECONFIG_OUT="${HOME}/.kube/config-persistent"
mkdir -p "$(dirname "$KUBECONFIG_OUT")"
(
  umask 077
  cat > "$KUBECONFIG_OUT" <<EOF
apiVersion: v1
kind: Config
clusters:
- name: persistent-cluster
  cluster:
    server: ${CLUSTER_URL}
    certificate-authority-data: ${CA_CERT}
users:
- name: persistent-user
  user:
    token: ${TOKEN}
contexts:
- name: persistent-context
  context:
    cluster: persistent-cluster
    user: persistent-user
current-context: persistent-context
EOF
)
unset TOKEN

echo "✅ Service account token created!"
echo ""
echo "📋 Token details:"
echo "Service Account: itl-automation-sa"
echo "Namespace: default"
echo "Permissions: cluster-admin"
echo ""
echo "🔐 The token was written to ${KUBECONFIG_OUT} (mode 600). It is not printed."
echo "   Use it with: KUBECONFIG=${KUBECONFIG_OUT} kubectl get nodes"
echo "   Delete the file and the secret itl-automation-token when the token is no longer needed."