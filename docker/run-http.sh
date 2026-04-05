#!/usr/bin/env sh
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PROJECT_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"

docker build -f "$PROJECT_ROOT/docker/Dockerfile" -t midpoint-mcp:local "$PROJECT_ROOT"
exec docker run --rm \
  --env-file "$PROJECT_ROOT/docker/.env" \
  -p "${MIDPOINT_MCP_PORT:-8000}:${MIDPOINT_MCP_PORT:-8000}" \
  midpoint-mcp:local
