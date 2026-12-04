# B站文稿采集（bilibili-transcript）

一个可安装到 Codex 的 skill，也可以直接作为 Python 命令行工具使用。优先提取可访问的 B 站字幕；没有可用字幕时准备音轨，并按需使用本地 SenseVoice 模型转写。支持批量、分 P、来源追溯和断点恢复。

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

## 安装为 Codex skill

将整个 `bilibili-transcript` 文件夹放到 Codex 的 `skills` 目录。默认位置为 `~/.codex/skills/bilibili-transcript`；设置了 `CODEX_HOME` 时使用该目录下的 `skills/bilibili-transcript`。

在对话中调用：

```text
使用 $bilibili-transcript 采集这些 B 站视频的文稿，保留来源和时间戳。
```

技能入口见 [SKILL.md](SKILL.md)。直接运行命令行工具时不需要安装到 Codex。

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

模型默认保存在 `~/.codex/cache/bilibili-transcript/models/sensevoice`，设置了 `CODEX_HOME` 时使用对应根目录。也可以用 `prepare_model.py --out "模型目录"` 和 `transcribe_sensevoice.py --model-dir "模型目录"` 指定其他位置。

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
agents/openai.yaml
references/data-contract.md
references/local-asr.md
scripts/bilibili_text.py
scripts/prepare_model.py
scripts/transcribe_sensevoice.py
scripts/requirements-asr.txt
scripts/test_bilibili_text.py
```

本项目采用 [MIT License](LICENSE)。版权署名使用 `bilibili-transcript contributors`，不包含个人姓名或联系方式。
