#!/usr/bin/env bash
# Idempotent: creates the kind cluster, builds/loads the service image, and
# applies manifests. Safe to re-run after any change.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLUSTER=lab3
IMAGE=emergency-calls-service:latest
WORKER_IMAGE=emergency-calls-worker:latest

if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --config "$ROOT/kind/kind-config.yaml" --name "$CLUSTER"
else
  echo "kind cluster '$CLUSTER' already exists, skipping creation"
fi

CP_NODE="${CLUSTER}-control-plane"
kubectl label node "$CP_NODE" role=infra --overwrite

docker build -t "$IMAGE" "$ROOT"
kind load docker-image "$IMAGE" --name "$CLUSTER"

docker build -t "$WORKER_IMAGE" -f "$ROOT/worker/Dockerfile" "$ROOT"
kind load docker-image "$WORKER_IMAGE" --name "$CLUSTER"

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

# --- Lab 4 Task 7: worker pool ---
kubectl apply -f "$ROOT/k8s/worker-configmap.yaml" -f "$ROOT/k8s/worker-deployment.yaml"
kubectl scale deployment/worker --replicas=0

# --- Task 4: monitoring (Helm) ---
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update prometheus-community >/dev/null

helm upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack \
  -f "$ROOT/monitoring/values-kube-prometheus-stack.yaml" \
  --wait --timeout 5m

set -a; source "$ROOT/.env"; set +a
helm upgrade --install postgres-exporter prometheus-community/prometheus-postgres-exporter \
  --set config.datasource.host=db-0.db.default.svc.cluster.local \
  --set-string config.datasource.port=5432 \
  --set config.datasource.user="$POSTGRES_USER" \
  --set config.datasource.passwordSecret.name=db-secret \
  --set config.datasource.passwordSecret.key=POSTGRES_PASSWORD \
  --set config.datasource.database="$POSTGRES_DB" \
  --wait --timeout 5m

helm upgrade --install metrics-server metrics-server --repo https://kubernetes-sigs.github.io/metrics-server/ \
  --set args={--kubelet-insecure-tls} \
  --wait --timeout 5m
