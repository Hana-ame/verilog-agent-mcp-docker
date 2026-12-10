#!/usr/bin/env bash
# Unified build helper:
#   FPGA_TOOLBOX_REPO=https://github.com/<you>/fpga_toolbox.git ./scripts/build.sh online
#   ./scripts/build.sh online --with-pi
#   ./scripts/build.sh offline
#   ./scripts/build.sh offline --with-pi
set -euo pipefail

MODE="${1:-online}"
INSTALL_PI="false"
IMAGE_TAG="${IMAGE_TAG:-verilog-agent-mcp:latest}"
FPGA_TOOLBOX_REPO="${FPGA_TOOLBOX_REPO:-https://github.com/Hana-ame/fpga_toolbox.git}"
FPGA_TOOLBOX_REF="${FPGA_TOOLBOX_REF:-main}"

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
echo "    FPGA_TOOLBOX_REPO=${FPGA_TOOLBOX_REPO} (${FPGA_TOOLBOX_REF})"

docker build \
    --build-arg "INSTALL_MODE=${MODE}" \
    --build-arg "INSTALL_PI=${INSTALL_PI}" \
    --build-arg "FPGA_TOOLBOX_REPO=${FPGA_TOOLBOX_REPO}" \
    --build-arg "FPGA_TOOLBOX_REF=${FPGA_TOOLBOX_REF}" \
    -t "${IMAGE_TAG}" \
    "${REPO_ROOT}"

echo "==> Build succeeded: ${IMAGE_TAG}"
echo "==> Running built-in self-test for fpga_toolbox & slim_mcp allowlist..."
docker run --rm --entrypoint python3 "${IMAGE_TAG}" -m slim_mcp.test_slim
