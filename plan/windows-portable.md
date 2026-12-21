# Windows 便携本地版实施计划

日期：2026-12-21

状态：已完成单机免 Docker 运行模式、模型下载校验脚本、Windows 便携包构建器与原生 `拾音.exe` 启动器；支持在 Windows 本机或 GitHub Actions `windows-latest` 一键构建绿色压缩包。

## 1. 目标与边界

- 让没有安装 Docker、Python 或 Node.js 的 Windows 用户解压压缩包后，双击 `拾音.exe`（或 `启动拾音.bat`）即可本地运行完整简谱扒谱 + 歌词语音对齐工作台。
- 复用现有 SQLite + `worker_backend=thread` 单进程能力，不破坏现有 Docker Compose / PostgreSQL / Redis / Celery / GPU quality Worker 标准部署。
- 不将模型权重提交进 Git 或公开分发包（尤其 GAME 1.0 权重为 `CC BY-NC-SA 4.0`），提供独立的 `下载模型.bat` 按官方链接与 SHA-256 校验按需下载。

## 2. 实施内容

- [x] **单进程静态托管与进程内语音对齐**：
  - `apps/api/app/config.py` 新增可选 `VSS_STATIC_WEB_DIR`；`apps/api/app/main.py` 在启用时自动挂载 `/api` 前缀路由（`include_in_schema=False`，不改变 OpenAPI 契约）与前端静态文件，免除 Nginx。
  - `apps/api/app/routes.py` 支持 `worker_backend=thread` 下进程内调用 Whisper + `stable-ts` 对齐纯文本歌词，无 Whisper 依赖时优雅回退纯文本 DP。
  - `workers/transcription/vss_worker/command.py` 为子进程输出补充 `encoding="utf-8", errors="replace"`，避免 Windows GBK 控制台编码异常；`lyrics_asr.py` 在非 Docker 环境默认缓存至 `data/models/whisper`。
- [x] **便携启动器与模型下载校验脚本**：
  - `scripts/launch-portable.py` 自动探测便携目录、注入 `ffmpeg` 与模型/数据路径环境变量、检测 GPU/CPU 与模型状态、自动分配空闲端口并拉起默认浏览器。
  - `scripts/download-portable-models.py` 校验并下载官方 GAME-1.0-medium（附 `CC BY-NC-SA 4.0` 提示）与 Whisper `small.pt`（MIT）。
- [x] **Windows 绿色包构建器与原生启动器**：
  - `scripts/portable/launcher.cs` 由 Windows 内置 `.NET Framework csc.exe` 编译为轻量原生 `拾音.exe`（~8 KB），无 PyInstaller 解压耗时与误报困扰。
  - `scripts/build-windows-portable.py` 组装官方 Python 3.11 嵌入式运行时、`ffmpeg.exe`、锁定 API 依赖（自动排除 Linux 专用 `uvloop`）、PyTorch（`cpu` 或 `cu128`）、Demucs、Basic Pitch、Whisper + `stable-ts`、固定 commit 的 GAME 与 torchcrepe、构建好的 `web/` 静态页与 `启动拾音.bat` / `下载模型.bat` / `使用说明.txt`。
  - `.github/workflows/build-windows-portable.yml` 提供手动触发（`workflow_dispatch`）一键在 `windows-latest` 构建 `cpu` / `cu128` 便携 zip 并上传 Artifact。

## 3. 已知限制与回退

- 便携版不内置 Inkscape / Verovio 渲染容器，直接支持导出 **简谱 SVG / MIDI / MusicXML**；简谱 PDF 可通过浏览器打印导出 SVG 为 PDF。
- 纯 CPU 轻薄本处理 4 分钟歌曲预计耗时约 3–6 分钟；带 NVIDIA 独显电脑使用 `cu128` 变体可加速至约 20–30 秒。
- 回退方案：所有便携逻辑由 `VSS_STATIC_WEB_DIR` 和独立脚本隔离，未设置时 API/Worker 行为与原 Docker 模式完全一致。
