#!/usr/bin/env bash
# Export a complete offline bundle on an internet-connected machine.
# Produces ./offline_bundle/ (and offline_bundle.tar.gz) for air-gapped Docker builds.
#
# To pack a locally patched fpga_toolbox checkout instead of cloning:
#   FPGA_TOOLBOX_LOCAL_DIR=/path/to/your/fpga_toolbox ./scripts/export_offline_bundle.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${REPO_ROOT}/offline_bundle"
EXPORT_PI="${EXPORT_PI:-false}"
EXPORT_MODELS="${EXPORT_MODELS:-true}"
PLATFORM="${TARGET_PLATFORM:-manylinux_2_28_x86_64}"
PY_VER="${TARGET_PY_VER:-3.12}"
FPGA_TOOLBOX_LOCAL_DIR="${FPGA_TOOLBOX_LOCAL_DIR:-}"
FPGA_TOOLBOX_REPO="${FPGA_TOOLBOX_REPO:-https://github.com/Hana-ame/fpga_toolbox.git}"
FPGA_TOOLBOX_REF="${FPGA_TOOLBOX_REF:-main}"

echo "==> Preparing offline bundle in: ${OUT_DIR}"
rm -rf "${OUT_DIR}/wheels" "${OUT_DIR}/fpga_toolbox" "${OUT_DIR}/pi_npm" "${OUT_DIR}/models_cache.tar.gz"
mkdir -p "${OUT_DIR}/wheels"

if [ -n "${FPGA_TOOLBOX_LOCAL_DIR}" ]; then
    echo "==> [1/4] Copying local fpga_toolbox from ${FPGA_TOOLBOX_LOCAL_DIR}..."
    cp -r "${FPGA_TOOLBOX_LOCAL_DIR}" "${OUT_DIR}/fpga_toolbox"
else
    echo "==> [1/4] Cloning fpga_toolbox (${FPGA_TOOLBOX_REPO} @ ${FPGA_TOOLBOX_REF})..."
    git clone --depth 1 --branch "${FPGA_TOOLBOX_REF}" "${FPGA_TOOLBOX_REPO}" "${OUT_DIR}/fpga_toolbox"
fi
rm -rf "${OUT_DIR}/fpga_toolbox/.git"

echo "==> [2/4] Downloading Python wheels (corvidex-mcp + pyyaml) for ${PLATFORM} / Python ${PY_VER}..."
python3 -m pip download \
    --dest "${OUT_DIR}/wheels" \
    --platform "${PLATFORM}" \
    --python-version "${PY_VER}" \
    --implementation cp \
    --only-binary=:all: \
    corvidex-mcp pyyaml \
  || python3 -m pip download --dest "${OUT_DIR}/wheels" corvidex-mcp pyyaml

if [ "${EXPORT_MODELS}" = "true" ]; then
    echo "==> [3/4] Exporting FastEmbed ONNX model cache via temporary Docker container..."
    if command -v docker >/dev/null 2>&1; then
        docker run --rm \
            -v "${OUT_DIR}:/out" \
            python:3.12-slim \
            bash -c '
                pip install --no-cache-dir --no-index --find-links=/out/wheels corvidex-mcp >/dev/null && \
                python3 -c "
from fastembed import TextEmbedding
for m in (\"jinaai/jina-embeddings-v2-base-code\", \"jinaai/jina-embeddings-v2-base-en\"):
    print(\"Pre-downloading:\", m)
    list(TextEmbedding(model_name=m).embed([\"module warmup; endmodule\"]))
" && \
                tar -czf /out/models_cache.tar.gz -C /root/.cache .
            '
    else
        echo "WARN: docker not found on host; skipping models_cache.tar.gz export."
        echo "      You can alternatively download the official air-gapped wheel from:"
        echo "      https://github.com/ru551n/corvidex-mcp/releases"
    fi
else
    echo "==> [3/4] Skipping model cache export (EXPORT_MODELS=false)."
fi

if [ "${EXPORT_PI}" = "true" ]; then
    echo "==> [4/4] Packing Pi Coding Agent npm tarball..."
    mkdir -p "${OUT_DIR}/pi_npm"
    (cd "${OUT_DIR}/pi_npm" && npm pack @earendil-works/pi-coding-agent)
else
    echo "==> [4/4] Skipping Pi npm export (set EXPORT_PI=true to include Pi)."
fi

echo "==> Creating portable archive: ${REPO_ROOT}/offline_bundle.tar.gz"
tar -czf "${REPO_ROOT}/offline_bundle.tar.gz" -C "${REPO_ROOT}" offline_bundle

echo "==> Done! Transfer this repo + offline_bundle.tar.gz to your air-gapped host, then run:"
echo "    tar -xzf offline_bundle.tar.gz && ./scripts/build.sh offline"
