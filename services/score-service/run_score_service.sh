#!/usr/bin/env bash
# Run the optional Spring Boot score sidecar (loopback by default).
# Usage:
#   ./services/score-service/run_score_service.sh              # file-backed H2 in PostgreSQL mode
#   ./services/score-service/run_score_service.sh --h2mem      # ephemeral in-memory H2
#   ./services/score-service/run_score_service.sh --postgres   # env-provided PostgreSQL / Supabase
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

: "${SCORE_SERVICE_HOST:=127.0.0.1}"
: "${SCORE_SERVICE_PORT:=8081}"
: "${SCORE_BOUNDARY:=local}"
export SCORE_SERVICE_HOST SCORE_SERVICE_PORT SCORE_BOUNDARY

if ! command -v mvn >/dev/null 2>&1; then
  echo "Apache Maven 3.9+ is required (JDK 17+). Run: mvn -f services/score-service/pom.xml verify" >&2
  exit 1
fi

profile=""
case "${1:-}" in
  "") ;;
  --h2mem) profile="h2mem" ;;
  --postgres) profile="postgres" ;;
  -h|--help)
    sed -n '2,6p' "${BASH_SOURCE[0]}"
    exit 0
    ;;
  *)
    echo "Unknown option: $1 (expected --h2mem, --postgres, or no argument)" >&2
    exit 2
    ;;
esac

if [[ "$profile" == "postgres" ]]; then
  : "${SPRING_DATASOURCE_URL:?SPRING_DATASOURCE_URL is required for --postgres}"
  : "${SPRING_DATASOURCE_USERNAME:?SPRING_DATASOURCE_USERNAME is required for --postgres}"
  : "${SPRING_DATASOURCE_PASSWORD:?SPRING_DATASOURCE_PASSWORD is required for --postgres}"
fi

if [[ -z "$profile" && -z "${SCORE_H2_PATH:-}" ]]; then
  mkdir -p ./data
  chmod 700 ./data 2>/dev/null || true
fi

args=()
if [[ -n "$profile" ]]; then
  args+=("-Dspring-boot.run.profiles=$profile")
fi

echo "Starting AlphaEvolve Studio score service on http://${SCORE_SERVICE_HOST}:${SCORE_SERVICE_PORT} (boundary=${SCORE_BOUNDARY})"
echo "OpenAPI JSON: /v3/api-docs   Swagger UI: /swagger-ui.html"
exec mvn -q "${args[@]}" spring-boot:run
