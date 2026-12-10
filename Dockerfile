# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG INSTALL_MODE=online
ARG INSTALL_PI=false
ARG FPGA_TOOLBOX_REPO=https://github.com/Hana-ame/fpga_toolbox.git
ARG FPGA_TOOLBOX_REF=main

ENV PYTHONUNBUFFERED=1 \
    CORVIDEX_MCP_PROJECT_DIR=/workspace \
    PYTHONPATH=/opt/verilog_ext

# 1. Core runtime tools (git is required by corvidex-mcp; curl/ca-certificates for optional Pi install)
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

# 2. Copy pure slim_mcp allowlist interface, Pi configs, and optional offline bundle
WORKDIR /opt/verilog_ext
COPY slim_mcp/ /opt/verilog_ext/slim_mcp/
COPY configs/ /opt/verilog_ext/configs/
COPY offline_bundle/ /opt/offline_bundle/

# 3. Install corvidex-mcp + fpga_toolbox (online OR offline via exported bundle)
RUN if [ "$INSTALL_MODE" = "offline" ]; then \
        echo "==> [OFFLINE MODE] Installing from /opt/offline_bundle" && \
        if [ ! -d /opt/offline_bundle/wheels ] || [ ! -d /opt/offline_bundle/fpga_toolbox ]; then \
            echo "ERROR: offline_bundle/wheels or offline_bundle/fpga_toolbox missing. Run ./scripts/export_offline_bundle.sh first." >&2 && \
            exit 1; \
        fi && \
        pip install --no-index --find-links=/opt/offline_bundle/wheels corvidex-mcp pyyaml && \
        pip install --no-index --no-deps /opt/offline_bundle/fpga_toolbox && \
        if [ -f /opt/offline_bundle/models_cache.tar.gz ]; then \
            mkdir -p /root/.cache && \
            tar -xzf /opt/offline_bundle/models_cache.tar.gz -C /root/.cache; \
        fi; \
    else \
        echo "==> [ONLINE MODE] Installing corvidex-mcp and cloning fpga_toolbox (${FPGA_TOOLBOX_REPO} @ ${FPGA_TOOLBOX_REF})" && \
        pip install --no-cache-dir corvidex-mcp pyyaml && \
        git clone --depth 1 --branch "${FPGA_TOOLBOX_REF}" "${FPGA_TOOLBOX_REPO}" /opt/fpga_toolbox && \
        pip install --no-cache-dir --no-deps /opt/fpga_toolbox; \
    fi

# 4. Optional: Install Pi Coding Agent inside Docker (INSTALL_PI=true)
RUN if [ "$INSTALL_PI" = "true" ]; then \
        echo "==> Installing Node.js 22 + Pi Coding Agent" && \
        if [ "$INSTALL_MODE" = "offline" ] && [ -d /opt/offline_bundle/pi_npm ]; then \
            apt-get update && apt-get install -y --no-install-recommends nodejs npm && rm -rf /var/lib/apt/lists/* && \
            npm install -g --offline --ignore-scripts /opt/offline_bundle/pi_npm/*.tgz; \
        else \
            curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && \
            apt-get install -y --no-install-recommends nodejs && rm -rf /var/lib/apt/lists/* && \
            npm install -g --ignore-scripts @earendil-works/pi-coding-agent; \
        fi && \
        mkdir -p /root/.pi/agent && \
        cp /opt/verilog_ext/configs/pi.in_docker.mcp.json /root/.pi/agent/mcp.json; \
    fi

# Remove temporary offline bundle artifacts to keep image clean
RUN rm -rf /opt/offline_bundle

WORKDIR /workspace

# Default entrypoint runs corvidex-mcp; override entrypoint to launch slim_mcp.server or pi
ENTRYPOINT ["corvidex-mcp"]
