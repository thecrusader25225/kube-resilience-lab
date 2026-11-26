#!/usr/bin/env bash
set -euo pipefail

: "${GRAFANA_TOKEN:?Set GRAFANA_TOKEN first}"

GRAFANA_URL="${GRAFANA_URL:-http://localhost:3000}"
DASHBOARD_FILE="monitoring/grafana/kube-resilience-lab.dashboard.json"

DASHBOARD_NAME=$(jq -r '.metadata.name' "$DASHBOARD_FILE")
NAMESPACE=$(jq -r '.metadata.namespace' "$DASHBOARD_FILE")

jq '{
  apiVersion,
  kind,
  metadata: {
    name: .metadata.name,
    namespace: .metadata.namespace
  },
  spec
}' "$DASHBOARD_FILE" | \
curl --fail-with-body -sS \
  -X PUT \
  "${GRAFANA_URL}/apis/dashboard.grafana.app/v2/namespaces/${NAMESPACE}/dashboards/${DASHBOARD_NAME}" \
  -H "Authorization: Bearer ${GRAFANA_TOKEN}" \
  -H "Content-Type: application/json" \
  --data-binary @-

echo
echo "Dashboard deployment completed."