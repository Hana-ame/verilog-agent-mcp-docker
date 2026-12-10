# verilog-agent-mcp-docker (Pi Edition)

专为 **Pi Coding Agent** 打造的轻量、零权责冲突 **Verilog / SystemVerilog Docker MCP 仓库**，支持**在线构建**、**脚本导出离线包构建**，以及**可选容器内置 Pi**。

## 架构分工（零权责冲突）

1. **`corvidex-mcp`**：专职 RTL 代码 + 设计文档的本地混合 RAG 检索与符号搜索（SQLite FTS5 + `sqlite-vec` + FastEmbed ONNX）。
2. **`fpga-toolbox-slim`**：clone `https://github.com/Hana-ame/fpga_toolbox`，通过白名单**仅暴露 5 个只读结构分析工具**（屏蔽其余 30 个未测/重型工具，不烧 Pi 上下文）：
   - `resolve_deps`（上游 `#2`：BFS 传递依赖闭包）
   - `extract_interfaces`（上游 `#4`：参数代入算位宽、自动识别 AXI/APB/Stream 等总线）
   - `classify_buses`（新增：按大类汇总总线 `memory_mapped` / `streaming` / `memory_phy` / `high_speed_io` / `peripheral` / `sv_interface`）
   - `classify_registers`（新增：分类寄存器 `csr_config` / `csr_status` / `fsm_state` / `cdc_sync` / `pipeline` / `counter_ptr` / `datapath_general`）
   - `classify_fifos`（新增：分类 FIFO：`sync`/`async`、`fwft`/`standard`、`skid_buffer`、厂商 IP `xpm_fifo`/`dcfifo`/`scfifo` 与 RTL 推断 FIFO）

## 一、在线构建

```bash
chmod +x scripts/*.sh

# 宿主机已装 Pi（镜像内不装 Pi）
./scripts/build.sh online

# 容器内一并安装 Pi Coding Agent
./scripts/build.sh online --with-pi
```

构建末尾会自动执行 `python3 -m toolbox_ext.test_classifier` 验证全部 5 个工具与白名单拦截。

## 二、离线安装（脚本导出离线包）

### 1. 联网机导出离线包
```bash
# 导出 fpga_toolbox 源码 + Python wheels + 预热好的 ONNX 模型缓存
./scripts/export_offline_bundle.sh

# 若内网需要在 Docker 内安装 Pi，附加 EXPORT_PI=true
EXPORT_PI=true ./scripts/export_offline_bundle.sh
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

## 四、CLI 直接测试分类器

```bash
docker run --rm --entrypoint python3 \
  -v /你的Verilog项目绝对路径:/workspace \
  verilog-agent-mcp:latest \
  -m toolbox_ext.rtl_classifier all /workspace/rtl/top.sv
```
