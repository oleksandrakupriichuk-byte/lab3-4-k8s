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
kubectl create secret generic db-secret --from-env-file="$ROOT/.env" --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f "$ROOT/k8s/db-service.yaml" -f "$ROOT/k8s/db-statefulset.yaml"
kubectl wait --for=condition=ready pod/db-0 --timeout=120s
kubectl delete job db-migrate --ignore-not-found
kubectl apply -f "$ROOT/k8s/db-migrate-job.yaml"
kubectl wait --for=condition=complete job/db-migrate --timeout=120s

# --- Task 3: web service ---
kubectl apply -f "$ROOT/k8s/web-configmap.yaml" -f "$ROOT/k8s/web-deployment.yaml" -f "$ROOT/k8s/web-service.yaml"
kubectl wait --for=condition=ready pod -l app=web --timeout=120s

# --- Task 4: monitoring (Helm) ---
# (helm install kube-prometheus-stack / postgres-exporter / metrics-server)
