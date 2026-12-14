#!/usr/bin/env bash
# Idempotent: creates the kind cluster, builds/loads the service image, and
# applies manifests. Safe to re-run after any change.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLUSTER=lab3
IMAGE=emergency-calls-service:latest

if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --config "$ROOT/kind/kind-config.yaml" --name "$CLUSTER"
else
  echo "kind cluster '$CLUSTER' already exists, skipping creation"
fi

CP_NODE="${CLUSTER}-control-plane"
kubectl label node "$CP_NODE" role=infra --overwrite

docker build -t "$IMAGE" "$ROOT"
kind load docker-image "$IMAGE" --name "$CLUSTER"

# --- Task 2: PostgreSQL ---
# (kubectl apply -f k8s/db-service.yaml -f k8s/db-statefulset.yaml, Secret, migrate Job)

# --- Task 3: web service ---
# (kubectl apply -f k8s/web-configmap.yaml -f k8s/web-deployment.yaml -f k8s/web-service.yaml)

# --- Task 4: monitoring (Helm) ---
# (helm install kube-prometheus-stack / postgres-exporter / metrics-server)
