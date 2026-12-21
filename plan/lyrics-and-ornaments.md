# 歌词对齐、简谱配词与前倚音标注实施计划

日期：2026-12-21

状态：一期（LRC/纯文本单调 DP 对齐 + 简谱歌词/倚音渲染 + 紧凑排版）与二期 A（本地 Whisper `small` + `stable-ts` 声学强制对齐与自动生成 LRC）已完成；SOFA 歌声专用声学对齐保留为远期可选候选。

## 1. 目标与边界

- 支持用户粘贴纯歌词或导入 `.lrc` 文件，自动将中文字/英文音节对齐到主旋律音符，并在简谱页与简谱 SVG/PNG/PDF 导出中展示歌词；五线谱保持不展示歌词。
- 结合音符时值、紧邻间隔、五声/级进音程与歌词音节边界，自动识别候选前倚音（`ornament = "grace_before"`），并允许用户在简谱编辑器里用 `G` 键随时在正式音符与前倚音之间切换（保留完整撤销/重做与原始 `performance_notes`）。
- 收缩简谱横向和纵向排版留白，提升单屏可读小节密度。

## 2. 分阶段方案

### 一期：LRC / 纯文本单调 DP 对齐与简谱倚音（已完成）

- [x] `ScoreNote` 扩展可选字段 `lyric`、`lyric_melisma`、`ornament`，`ScoreProject` 扩展 `lyrics_source`；重新量化与编辑保存保持兼容与保留。
- [x] 实现 `apps/api/app/lyrics.py` 与 `POST /v1/projects/{project_id}/lyrics`，支持 LRC 多时间戳展开、`[offset]`、制作人员行过滤、中文按字分词、单调 DP 音节对齐和前倚音候选识别。
- [x] 简谱布局器收紧边距与行高，渲染下方歌词、一字多音提示与左上标前倚音+弧线，且不破坏原有音符选中、拖拽和撤销体验。
- [x] 后端简谱 SVG 导出同步支持歌词与前倚音渲染。

### 二期 A：本地 Whisper + stable-ts 声学强制对齐（已完成）

- [x] 基于现有 GPU quality Worker 基础层新增 `infra/docker/Dockerfile.worker-asr-base`，固定安装 `openai-whisper==20250625`、`stable-ts==2.19.1` 与 `torchaudio==2.8.0+cu128`（代码与权重均为 MIT）；权重默认下载到 `model-cache` 卷的 `/models/whisper`，不进入镜像或 Git。
- [x] 新增 Worker 模块 `workers/transcription/vss_worker/lyrics_asr.py` 与 Celery 任务 `transcription.align_lyrics`，使用 `stable_whisper` `model.align(..., language="zh", original_split=True)` 将纯歌词与分离人声 `vocals.wav` 强制对齐，返回每行/每字毫秒时间轴及 `[mm:ss.xx]` 格式 `generated_lrc`。
- [x] API `apps/api/app/lyrics.py` 升级时间轴引导全局单调 DP（`_align_timed_syllables_dp`），含跨间奏拖尾与折叠短段修复、行首休止防串行约束，确保整曲无累积偏移；前端新增“语音模型对齐时间轴”开关与“填入生成的 LRC”微调入口。
- [x] 实测验证（3 分 42 秒中文流行人声《不堪人间-3》，422 音符 / 34 行 417 字）：RTX 5060 Ti 上对齐耗时约 3 秒（首次下载 `small.pt` 461 MB 后复用缓存），34/34 行含 24 秒间奏全部锁准，最终对齐 401/417 字且无跨行偏移。

### 二期 B：远期可选歌声专用强制对齐（SOFA）

- [ ] 核对 [qiuqiao/SOFA](https://github.com/qiuqiao/SOFA) 上游 commit、中文歌声 checkpoint 来源、SHA-256 与非商用许可条款（当前登记在 `docs/model-licenses.md` 为待核实候选）。
- [ ] 在 quality Worker 中以只读挂载方式接入 SOFA，产出字级毫秒起止区间，替代/加强 LRC 窗口内的 DP 分配，同时保留一期 LRC/纯文本 DP 作为无权重回退路径。

## 3. 验收标准与回退

- 粘贴或导入 `.lrc` 后，简谱音符下方正确显示对应汉字，五线谱不显示歌词；重新量化不丢失已对齐歌词和倚音标记。
- 按 `G` 键可在正式音符与前倚音间切换，支持 Ctrl+Z 撤销，且不破坏演唱版毫秒数据。
- 回退方案：一期字段全为可选扩展，清空歌词或关闭倚音标记即可完全回到纯数字简谱状态。
