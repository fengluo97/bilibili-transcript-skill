# 本地识别与依赖

仅在音频路径需要时阅读。优先复用可工作的环境，不为字幕采集安装模型；不要将某个工作目录里的环境写成技能固定依赖。

## 环境

采集与核验脚本用Python标准库。音轨下载后需要PATH中可用的`ffmpeg`、`ffprobe`。SenseVoice参考后端需`requirements-asr.txt`中的Python包，可放在任务环境的独立虚拟环境中，例如`.venv`。脚本不要求安装任何智能体产品或SDK。

```text
uv venv "缓存目录/.venv"
uv pip install --python "虚拟环境的python路径" -r scripts/requirements-asr.txt
```

没有uv也可用`python -m venv`及该环境中的pip。运行时使用该环境Python的完整路径，无须改变全局Python或持久环境变量。PowerShell执行带引号的路径需使用`&`。

## 模型

模型缓存不依赖智能体的安装目录。`prepare_model.py`与`transcribe_sensevoice.py`共用以下默认规则：

- 设置`BILIBILI_TRANSCRIPT_CACHE_DIR`时，模型位于该目录下的`models/sensevoice`。
- Windows：`%LOCALAPPDATA%/bilibili-transcript-skill/models/sensevoice`；未设置`LOCALAPPDATA`时使用`~/AppData/Local`作为缓存根目录。
- macOS：`~/Library/Caches/bilibili-transcript-skill/models/sensevoice`。
- Linux及其他平台：`${XDG_CACHE_HOME:-~/.cache}/bilibili-transcript-skill/models/sensevoice`。

命令行参数`prepare_model.py --out`及`transcribe_sensevoice.py --model-dir`可分别覆盖模型目录。旧版保存在`.codex`下的模型可用`--from-dir`导入，或用`--model-dir`继续使用原目录；不会自动移动或删除旧缓存。

```text
python scripts/prepare_model.py
python scripts/prepare_model.py --from-dir "已有SenseVoice模型目录"
python scripts/prepare_model.py --check
```

目录需包含`model.int8.onnx`和`tokens.txt`。脚本从模型发布者的[Hugging Face仓库](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17)获取，校验固定版本的大小和SHA256，约240MB，不随技能打包。大文件采用可恢复小块、有界并发和重试，必须核对HTTP 206与Content-Range；仅核对下载字节数不足以防止错位或重复块。

小块缓存通过最终整文件哈希确认，失败时不能提交模型；若已有块同长度却内容损坏，需要重取对应缓存或重新建下载目录。缓存内只保存本技能生成的数据，清理前核实路径。

## 识别

```text
python scripts/transcribe_sensevoice.py --root "采集输出目录"
python scripts/transcribe_sensevoice.py --part "某个分P目录" --model-dir "模型目录" --language zh
```

参考后端用CPU，默认30秒非重叠窗口、4个一批、6个推理线程。参数可调整；它们不是内容分章长度。不要并发多个推理进程抢占同一设备或写同一分P；多个下载可独立进行，但有界并发即可。

脚本自动跳过字幕来源的分P，逐条续识别音频来源的分P；每批保存进度，最后统一输出规范文本和验证报告。其他后端可输出更细粒度时间，但需同样检查完整性、记录模型来源，保留未修订结果。

接口返回空字幕不代表必须立即安装本后端：如果已授权的页面能取字幕，或现成工具能更好满足语言与精度要求，优先用合适路径。
