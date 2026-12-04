# B站文稿采集（bilibili-transcript-skill）

一个面向不同智能体的通用 skill：通过 `SKILL.md` 提供任务流程，通过独立 Python 脚本完成采集和转写。任何能够读取 Markdown、访问文件并执行 Python 命令的智能体都可以使用；也可以直接在终端运行，不依赖 Codex、特定模型或智能体 SDK。

优先提取可访问的 B 站字幕；没有可用字幕时准备音轨，并按需使用本地 SenseVoice 模型转写。支持批量、分 P、来源追溯和断点恢复。

仓库只包含技能说明、源码、离线测试和依赖清单，不附带登录凭据、真实采集记录、媒体文件或模型。

## 能做什么

- 接受 BV 号、av 号、视频链接、b23 短链接和链接列表。
- 未指定分 P 时检查全部分 P；指定 `?p=2` 时只处理对应分 P。
- 优先保存字幕原文、语言、时间范围和来源；按 BV/CID 去重。
- 无可用字幕时下载并校验完整音轨，生成供本地识别的单声道 16 kHz WAV。
- 支持分批识别和恢复进度，检查文本、时间范围和来源一致性。

不采集评论或弹幕。摘要、学习笔记和人工修订由用户另行指定。

## 环境要求

| 路径 | 依赖 |
| --- | --- |
| 视频信息、字幕采集、数据核验 | Python 3.10 或更新版本，仅标准库 |
| 音频下载与解码 | PATH 中可用的 FFmpeg、FFprobe |
| 可选本地语音识别 | `scripts/requirements-asr.txt` 中的包，以及另行下载的模型 |

本地识别参考后端使用 CPU，无需 GPU。模型约 240 MB，下载器校验预置的文件大小和 SHA256。平台接口、登录状态和网络条件可能影响采集结果。

## 在不同智能体中使用

克隆仓库，或下载并解压完整目录：

```shell
git clone https://github.com/fengluo97/bilibili-transcript-skill.git
```

保留 `SKILL.md`、`scripts/` 和 `references/` 的相对目录结构。不同宿主的安装位置、技能发现和调用语法可能不同：

- **支持 `SKILL.md` 技能加载的宿主**：将整个 `bilibili-transcript-skill` 目录放入该宿主的技能目录，按其技能机制加载。
- **能读文件和执行命令的其他智能体**：让智能体先读取仓库中的 `SKILL.md`，再依照其中的相对路径调用脚本，无需专用插件。
- **直接使用命令行**：按照下文执行脚本，无需安装智能体。

通用提示示例：

```text
请读取 bilibili-transcript-skill/SKILL.md，按其中的流程采集这些 B 站视频的文稿，保留来源和时间戳。
```

运行仍需要下文列出的 Python、网络及相应依赖；只提供聊天且不能读文件或执行命令的环境，需要宿主补充工具。跨智能体使用不代表已经逐一验证所有智能体产品。

### Codex 安装示例（可选）

Codex 是一种可用的宿主。将整个目录放到 `~/.codex/skills/bilibili-transcript-skill`；设置了 `CODEX_HOME` 时使用该根目录下的 `skills/bilibili-transcript-skill`。

可在支持该语法的宿主中调用：

```text
使用 $bilibili-transcript-skill 采集这些 B 站视频的文稿，保留来源和时间戳。
```

`agents/openai.yaml` 只提供 OpenAI 宿主使用的可选界面元数据，其他宿主可以忽略。核心入口 [SKILL.md](SKILL.md)、参考文档与 Python 脚本不依赖此文件。

## 命令行使用

以下命令在仓库根目录执行。将命令中的 `视频URL或BV号` 换成实际输入；该字符串只是占位说明。

```shell
python scripts/bilibili_text.py inspect "视频URL或BV号"
python scripts/bilibili_text.py collect "视频URL或BV号" --out "output"
python scripts/bilibili_text.py collect "视频URL或BV号" --mode subtitles --out "output"
python scripts/bilibili_text.py collect --input-file "links.txt" --out "output"
```

`links.txt` 每行一个输入，空行与以 `#` 开头的行会被忽略。默认 `--mode auto` 优先采集字幕，否则准备音频；`--mode subtitles` 只尝试字幕；`--mode audio` 直接准备音频。

返回 `audio_ready` 表示音频已准备，尚未生成文稿。`subtitle_unavailable` 会区分需要登录、没有可访问字幕和请求失败，不能一概理解成视频没有字幕。

### 可选：本地转写

创建独立环境并安装依赖。PowerShell 示例：

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r scripts/requirements-asr.txt
& .\.venv\Scripts\python.exe scripts/prepare_model.py
& .\.venv\Scripts\python.exe scripts/transcribe_sensevoice.py --root "output"
```

macOS / Linux：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r scripts/requirements-asr.txt
.venv/bin/python scripts/prepare_model.py
.venv/bin/python scripts/transcribe_sensevoice.py --root "output"
```

模型默认保存在操作系统的用户缓存目录，不依赖 `CODEX_HOME`：

| 平台 | 默认模型目录 |
| --- | --- |
| Windows | `%LOCALAPPDATA%/bilibili-transcript-skill/models/sensevoice` |
| macOS | `~/Library/Caches/bilibili-transcript-skill/models/sensevoice` |
| Linux / 其他平台 | `${XDG_CACHE_HOME:-~/.cache}/bilibili-transcript-skill/models/sensevoice` |

Windows 未设置 `LOCALAPPDATA` 时使用 `~/AppData/Local` 作为缓存根目录。设置 `BILIBILI_TRANSCRIPT_CACHE_DIR` 可覆盖技能缓存目录，模型放在其 `models/sensevoice` 子目录。也可以用 `prepare_model.py --out "模型目录"` 和 `transcribe_sensevoice.py --model-dir "模型目录"` 显式指定模型位置。

旧版模型可用 `prepare_model.py --from-dir "旧模型目录"` 导入新位置，或用 `--model-dir` 直接复用，不会自动移动或删除原缓存。

参考后端默认使用连续的 30 秒识别窗口，时间标记属于窗口级，不能当作逐句或逐词对齐。更多设置见 [本地识别与依赖](references/local-asr.md)。

### 核验与恢复

```shell
python scripts/bilibili_text.py verify "output/BVxxxxxxxxxx/p001_CID"
```

把占位路径换成实际分 P 目录。重跑可复用匹配的已验证结果；音频准备完后可直接续跑识别。输入音频、模型或识别配置改变时，先检查已有结果，再显式使用 `--refresh` 重建对应生成缓存。

`complete` 表示数据通过程序核验，不代表人工精校。`batch.json` 是采集阶段快照，识别完成后应查看各分 P 的 `status.json` 并重新核验。

## 输出结构

```text
output/
  batch.json
  BVxxxxxxxxxx/
    video.json
    p001_CID/
      metadata.json
      status.json
      segments.jsonl
      subtitle.raw.json       # 字幕路径
      audio.m4a               # 音频路径
      audio_16k.wav
      asr.config.json         # 本地识别路径
      asr.progress.jsonl
```

部分文件只在相应路径产生。字段、状态和验证语义见 [数据约定](references/data-contract.md)。

## 凭据与分享运行结果

采集脚本可从当前进程的 `BILIBILI_COOKIE` 环境变量读取用户自行提供的 Cookie；源码没有内置 Cookie，也不读取浏览器凭据数据库。请求头构造逻辑只向 B 站域名附加 Cookie。无需登录即可完成的采集不必设置该变量。

本地识别脚本使用本地模型推理，未实现上传音频的调用；采集和模型准备需要访问 B 站、返回的媒体/字幕地址及模型下载服务。

运行结果与仓库源码应分别管理：

- 状态、批次结果和终端输出可能包含本机绝对路径、异常详情；失败记录可能保留原始输入链接及其查询参数。
- 元数据和文稿会记录视频标题、发布账号、来源及采集内容。分享前检查是否适合公开。
- `.gitignore` 已排除常见凭据文件、缓存、模型、媒体和标准采集产物。它不会清除已被 Git 跟踪的文件或历史提交，也无法覆盖任意命名的私人文件。
- 本仓库 MIT 许可证适用于本项目代码和文档；第三方依赖、模型和采集内容遵循各自的许可或使用条件。

## 离线测试

```shell
python -B -m unittest discover -s scripts -p "test_*.py" -v
```

测试使用虚构视频身份、模拟接口和临时目录，不需要真实 Cookie、联网采集或下载模型。`-B` 避免写入 Python 字节码缓存。

## 仓库结构与许可

```text
SKILL.md
README.md
LICENSE
.gitignore
agents/openai.yaml            # 可选的 OpenAI 宿主界面配置
references/data-contract.md
references/local-asr.md
scripts/bilibili_text.py
scripts/prepare_model.py
scripts/transcribe_sensevoice.py
scripts/requirements-asr.txt
scripts/test_bilibili_text.py
```

本项目采用 [MIT License](LICENSE)。版权署名使用 `bilibili-transcript-skill contributors`。
