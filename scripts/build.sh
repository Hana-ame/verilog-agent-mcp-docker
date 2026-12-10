#!/usr/bin/env bash
# Unified build helper:
#   ./scripts/build.sh online            # Online build, without Pi
#   ./scripts/build.sh online --with-pi  # Online build, with Pi inside Docker
#   ./scripts/build.sh offline           # Offline build using ./offline_bundle/
#   ./scripts/build.sh offline --with-pi # Offline build with Pi
set -euo pipefail

MODE="${1:-online}"
INSTALL_PI="false"
IMAGE_TAG="${IMAGE_TAG:-verilog-agent-mcp:latest}"

for arg in "$@"; do
    if [ "${arg}" = "--with-pi" ]; then
        INSTALL_PI="true"
    fi
done

if [ "${MODE}" != "online" ] && [ "${MODE}" != "offline" ]; then
    echo "Usage: $0 <online|offline> [--with-pi]" >&2
    exit 2
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "==> Building ${IMAGE_TAG} (INSTALL_MODE=${MODE}, INSTALL_PI=${INSTALL_PI})"

docker build \
    --build-arg "INSTALL_MODE=${MODE}" \
    --build-arg "INSTALL_PI=${INSTALL_PI}" \
    -t "${IMAGE_TAG}" \
    "${REPO_ROOT}"

echo "==> Build succeeded: ${IMAGE_TAG}"
echo "==> Running built-in self-test for slim MCP & RTL classifier..."
docker run --rm --entrypoint python3 "${IMAGE_TAG}" -m toolbox_ext.test_classifier
