# computer-course-study

[![CI](https://github.com/UEPBFOM/computer-course-study/actions/workflows/ci.yml/badge.svg)](https://github.com/UEPBFOM/computer-course-study/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[English](README.md) | **简体中文**

一个面向 **Codex / 通用 Coding Agent** 的学习型 Skill 与确定性工具链：把计算机公开课（如 UC Berkeley CS61C）或各类学习视频，转化为**带时间戳证据与视频原帧的中文“代听课长文”**、学习提纲、主动回忆题、双语字幕，以及跨讲次累积概念的 **Obsidian 知识库**。

> Agent 执行规范见 [SKILL.md](SKILL.md)，详细输出与校验契约见 [references/](references/)。

## 试读 CS61C · 基址寄存器是 x4 还是 x2？

**[▶ 从 YouTube 链接到 Obsidian 知识图谱 · 1 分 19 秒](docs/demo/walkthrough.mp4)**

全英文画面，纯音乐伴奏。前半段重演对话与工具调用，后半段展示 Obsidian 中的英文示例笔记，用动画串起第 7 讲和第 11 讲的概念。

英文字幕在 03:06 提到 x4。你能在这张课件里找到两处证据，判断实际用的是哪个寄存器吗？

[![UC Berkeley CS61C · Garcia & Nikolić · CC BY-NC-SA · S-Format Example](docs/demo/cs61c-sw.jpg)](docs/demo/README.md)

**[打开演示，核对双语字幕、读指令推导，再做一道自测题 →](docs/demo/README.md)** · [CS61C 11.5 · 03:31](https://www.youtube.com/watch?v=JmxA8jF-LME&t=211s)

## 为什么不是“普通 AI 视频摘要”

| 对比项 | 常见 AI 视频总结 | computer-course-study |
|---|---|---|
| 主产物形态 | 碎片化 5–10 条要点，读完仍抓不住推导脉络 | **连贯的“代听课长文”**（动机 → 例子 → 推广 → 反例/边界 → 结论 → 过渡） |
| 幻觉控制 | 讲师原话与模型脑补混为一谈 | 强制区分**课程内容（附时间戳）/ 辅助推断 / 补充例子**，附**省略内容账本** |
| 视觉证据 | 要么纯文字，要么宣称“看完了视频” | 按场景变化抽样原帧，**画面直接可见内容**与**字幕推断**严格分开 |
| 多片段长课 | 拼接失真或按片段割裂总结 | 保留各片段独立本地时间轴，在长文中跨片段重建单一完整论证 |
| 知识沉淀 | 看完即丢，笔记越攒越散 | **每门课一个稳定概念节点**，用管理块增量更新，保护 Obsidian 中的手写批注 |

## 流水线架构

```mermaid
flowchart LR
    A["视频链接 / 本地媒体"] --> B["ingest_video<br/>原生字幕或 faster-whisper + ffmpeg 抽帧"]
    B --> C["translate_transcript<br/>8-12s 语义合并 + 离线 Argos / API 翻译<br/>（中文视频 auto 自动跳过）"]
    C --> D["study_course<br/>重叠分块 + 缓存 + 两步合成<br/>（元数据 JSON + 纯 Markdown 长文）"]
    D --> E["build_obsidian_vault<br/>跨讲概念增量管理块 + 断链校验"]
    P["course-profiles/<course><br/>四层配置 + 术语表 + JSON Specs"] -.-> D
    P -.-> F["publish_course / inspect_context<br/>会话精写发布与关键帧字幕核对"]
    F --> E
```

| 阶段 | 脚本 | 说明 |
|---|---|---|
| 视频采集与抽帧 | [scripts/ingest_video.py](scripts/ingest_video.py) | 优先拉取原生/自动字幕，否则用 `yt-dlp` + `faster-whisper` 本地转写，并用 `ffmpeg` 场景变化抽帧 |
| 字幕合并与翻译 | [scripts/translate_transcript.py](scripts/translate_transcript.py) | 合并为 8–12s 语义字幕块，按内容哈希缓存翻译；`--mode auto` 自动识别中文跳过翻译 |
| 多片段编排与合成 | [scripts/study_course.py](scripts/study_course.py) | 统一调度采集、翻译、分块、两步合成（元数据 JSON + 纯 Markdown 长文）、DAG 去环与截断熔断 |
| 会话精写发布 | [scripts/publish_course.py](scripts/publish_course.py) | 基于 JSON Specs 发布人工/会话精写讲次，默认跳过已发布讲次以免覆盖手改内容 |
| 关键帧与字幕查看 | [scripts/inspect_context.py](scripts/inspect_context.py) | 列出抽样帧索引或输出选定关键帧前后的字幕窗口，便于核对图文证据 |
| Obsidian Vault 构建 | [scripts/build_obsidian_vault.py](scripts/build_obsidian_vault.py) | 增量写入管理块、保护手写批注与 `graph.json`，扫描全库 WikiLink 与图片断链 |

## 三种典型用法

### 1. 系列英文公开课（配合 `course-profiles/`）

复制 [profiles/_new-course](profiles/_new-course) 到你的学习工作区 `course-profiles/<course>/`，填写 `profile.json`（课程名、Vault 路径、术语表等）：

```bash
cd <workspace>
# 仅准备素材（采集 + 翻译 + 分块），不调用分析 API
python <skill>/scripts/study_course.py --profile <course> --lecture lec15 --segment 15.1=<url> --prepare-only

# 挑关键帧与核对前后字幕
python <skill>/scripts/inspect_context.py <course> frames 15
python <skill>/scripts/inspect_context.py <course> cues 15

# 发布到 Obsidian Vault（已发布讲次默认跳过；演练重建请用副本 + --republish）
python <skill>/scripts/publish_course.py <course> 15
python <skill>/scripts/publish_course.py <course> 15 --vault <vault-copy> --republish
```

配置按四层深度合并：`profiles/_defaults` → 工作区 `_defaults` → 课程 `profile.json` → 不入库的 `profile.local.json`。术语表默认不加载，可按课程在 `translation.glossary` 中指定内置表（如 [computer-architecture.json](profiles/_glossaries/computer-architecture.json)）或自定义 JSON。

### 2. 单集学习视频 / 科普 / 技术分享

无需建 `course-profiles/`，通过 `--video` 快捷入口和 3 个正交选项即可适配任意学科与时长：

```bash
# 英文数理科普（自动翻译 + 单视频篇幅校验 + 数理推导视角）
python <skill>/scripts/study_course.py --video "<url-or-file>" --domain stem --prepare-only

# 中文人文/社科/技术视频（auto 自动识别中文跳过翻译，不依赖 Argos 或翻译 API）
python <skill>/scripts/study_course.py --video "<url-or-file>" --domain humanities --translation-mode auto --prepare-only
```

- `--translation-mode auto|translate|none`：`auto`（默认）检测中文字幕（排除含汉字的日/韩文）并自动跳过翻译，不污染翻译缓存。
- `--study-mode course|video`：`course`（默认）按系列大课严格校验；`video`（`--video` 自动启用）放宽篇幅与概念数下限（1–15 个），并自动生成防碰撞 slug。
- `--domain cs|stem|humanities|general`：切换 Prompt 讲解视角，默认 `cs` 保持与计算机课程完全兼容。

## 安装与测试

```powershell
scripts\setup.ps1                      # Windows
```

```bash
scripts/setup.sh                       # macOS / Linux / WSL
```

脚本会创建 `.venv` 并安装核心依赖（`scripts/requirements.txt`）。抽帧需要 `PATH` 中有 `ffmpeg`/`ffprobe`。`openai-whisper`（会拉取 PyTorch）已移至可选依赖，按需加 `-WithOpenAIWhisper` / `--with-openai-whisper` 安装。离线翻译可将本地 `translate-en_zh-*.argosmodel` 路径配到 `ARGOS_MODEL_FILE` 或 `profile.json` 的 `translation.argos_model_file`。

运行全部离线单元测试（零外部网络依赖，约 0.3 秒）：

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

## 开源协议

[MIT](LICENSE)。本协议仅覆盖本仓库的代码与文档；你通过本工具从具体课程生成的笔记、字幕与抽样帧仍受原课程自身条款约束。
