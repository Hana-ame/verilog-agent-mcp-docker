# verilog-agent-mcp-docker (Pi Edition)

专为 **Pi Coding Agent** 打造的轻量、零权责冲突 **Verilog / SystemVerilog Docker MCP 仓库**，支持**在线构建**、**脚本导出离线包构建**，以及**可选容器内置 Pi**。

本仓库**不包含**任何分类器实现代码，仅负责镜像构建、离线导出和纯白名单 MCP 接口封装（`slim_mcp/server.py`）；3 个 `classify_*` 工具的实现以独立补丁形式随仓库提供：`patches/fpga_toolbox-rtl-classifier.patch`。

## 架构分工

1. **`corvidex-mcp`**：专职 RTL 代码 + 设计文档的本地混合 RAG 检索与符号搜索（SQLite FTS5 + `sqlite-vec` + FastEmbed ONNX）。
2. **`fpga_toolbox`（外部仓库）**：承载全部工具实现与 Schema（包含 `resolve_deps`、`extract_interfaces` 以及通过独立补丁 `fpga_toolbox-rtl-classifier.patch` 合入的 `classify_buses`、`classify_registers`、`classify_fifos`）。
3. **`slim_mcp/server.py`（纯接口白名单层）**：零业务逻辑、零自定义 Schema，仅从 `fpga_toolbox.registry.TOOL_REGISTRY` 读取白名单内 5 个工具并透传 `call_tool()`，屏蔽其余 30 个工具。

## 前置步骤：将独立补丁合入你的 `fpga_toolbox` 仓库

```bash
cd /path/to/your/fpga_toolbox
git apply /path/to/verilog-agent-mcp-docker/patches/fpga_toolbox-rtl-classifier.patch
git commit -am "feat(rtl): add classify_buses, classify_registers, classify_fifos"
```

补丁在 upstream `main`（`78ab2fa`）上 `git apply --check` 干净通过：新增 `fpga_toolbox/rtl/rtl_classifier.py`，并在 `fpga_toolbox/registry.py` 的 `TOOL_REGISTRY` 中注册 3 个分类器，注册表从 32 项增至 35 项。

## 一、在线构建

将 `FPGA_TOOLBOX_REPO` / `FPGA_TOOLBOX_REF` 指向你合入补丁后的 `fpga_toolbox` 仓库：

```bash
chmod +x scripts/*.sh

# 宿主机已装 Pi（镜像内不装 Pi）
FPGA_TOOLBOX_REPO=https://github.com/<you>/fpga_toolbox.git \
FPGA_TOOLBOX_REF=main \
  ./scripts/build.sh online

# 容器内一并安装 Pi Coding Agent
FPGA_TOOLBOX_REPO=https://github.com/<you>/fpga_toolbox.git \
FPGA_TOOLBOX_REF=main \
  ./scripts/build.sh online --with-pi
```

构建末尾会自动执行 `python3 -m slim_mcp.test_slim`，验证 5 个工具在 `fpga_toolbox.registry` 中全部就绪且 `slim_mcp.server` 严格拦截其余工具。

## 二、离线安装（脚本导出离线包）

### 1. 联网机导出离线包
```bash
# 直接打包本地已打补丁的 fpga_toolbox（也可改用 FPGA_TOOLBOX_REPO 远程 clone）
FPGA_TOOLBOX_LOCAL_DIR=/path/to/your/fpga_toolbox \
  ./scripts/export_offline_bundle.sh

# 若内网需要在 Docker 内安装 Pi，附加 EXPORT_PI=true
EXPORT_PI=true FPGA_TOOLBOX_LOCAL_DIR=/path/to/your/fpga_toolbox \
  ./scripts/export_offline_bundle.sh
```
生成 `offline_bundle.tar.gz`，连同本仓库一起拷到断网主机。

### 2. 断网机离线构建
```bash
tar -xzf offline_bundle.tar.gz

# 离线构建（不装 Pi）
./scripts/build.sh offline

# 离线构建（含 Pi）
./scripts/build.sh offline --with-pi
```

## 三、在 Pi 中使用

### 方式 A：宿主机 Pi 接入 Docker MCP（不装 Pi 进容器）
将 `configs/pi.mcp.json` 复制到项目根目录 `.pi/mcp.json`（或全局 `~/.pi/agent/mcp.json`），替换 `/ABS/PATH/TO/YOUR/RTL_PROJECT` 为你的 Verilog 项目绝对路径，进 `pi` 后执行 `/mcp` 即可看到 `corvidex-mcp` 与 `fpga-toolbox-slim`。

> 注意：MCP stdio 必须用 `docker run -i --rm`，**切勿加 `-t`**。

### 方式 B：直接启动容器内置 Pi（`--with-pi` 构建）
```bash
docker run -it --rm \
  --entrypoint pi \
  -v /你的Verilog项目绝对路径:/workspace \
  -v corvidex-data:/root/.local/share \
  -v corvidex-cache:/root/.cache \
  verilog-agent-mcp:latest
```
容器内 `/root/.pi/agent/mcp.json` 已预置好双 MCP，无需再配。

## 四、CLI 直接运行分类器

```bash
docker run --rm --entrypoint python3 \
  -v /你的Verilog项目绝对路径:/workspace \
  verilog-agent-mcp:latest \
  -m fpga_toolbox.rtl.rtl_classifier all /workspace/rtl/top.sv
```
