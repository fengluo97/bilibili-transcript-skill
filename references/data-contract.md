# 数据约定

## 目录与身份

```text
输出目录/
  batch.json
  BVxxxxxxxxxx/
    video.json
    p001_CID/
      metadata.json
      status.json
      subtitle.raw.json          有字幕时
      audio.m4a                  走音频路径时
      audio_16k.wav
      asr.config.json
      asr.progress.jsonl
      segments.jsonl
```

以BV和CID作为身份，不依赖可能变化或不适合文件名的标题。URL中的`p`只选该分P，未指定则采集视频返回的全部分P。两条输入指向同一BV/CID只处理一次。`video.json`是本次选取信息；各分P目录保留自己完整的身份，重复选取不会把其他已成功的分P删除。

## 元数据与文本

`metadata.json`包含`schema_version`、`bvid`、`aid`、`cid`、`page`、`title`、`video_title`、`uploader`、规范URL、`duration_seconds`、`requested_language`、`fetched_at`和`source`。发布账号不一定是原作者，交付时不要混淆。

`source.type`：

- `subtitle`：实际字幕语言、字幕ID、自动字幕标记及接口原始类型字段。`ai-`前缀可确认自动字幕；其他字幕若无明确标记，`automatic`为`null`，不能直接当作人工字幕。偏好语言没有字幕时，采集器可选择其他可访问语言；以实际语言为准。
- `audio`：音轨和解码文件名；意味着仍需识别，不是已有文稿。
- `asr`：后端和版本、模型与词表SHA256、音频SHA256、请求语言、时间精度。强制语言不等于检测出的语言；检测值未知时为`null`。

`segments.jsonl`一行一条，统一字段：

```json
{"index":0,"start":0.0,"end":30.0,"text":"识别或字幕文本","source":"asr","timing_precision":"window"}
```

时间为该分P内的秒数，索引从0开始。`source`为`subtitle`或`asr`；`timing_precision`为`subtitle`或`window`。当前SenseVoice示例使用连续、互不重叠的窗口，窗口边缘可能切词；原文逐句精度要求较高时更换对齐后端或复核边界，不能仅将窗口均分伪造句子时间。其他后端可扩展字段，但保留这些基本语义。

## 状态和恢复

状态为`collecting`、`subtitle_unavailable`、`audio_ready`、`recognizing`、`complete`或`failed`。只在文本写出且验证成功后提交`complete`。

字幕不可访问原因包括`login_required`、`no_accessible_subtitle`、`request_failed`。不要把这三者合并成“无字幕”。单条失败有单条记录，`batch.json`列出本轮所有结果；它不随后续ASR自动更新。

ASR逐批写入`asr.progress.jsonl`，配置包含输入和模型指纹。恢复时只允许修复最后一条未写完的JSON；中间损坏、重复索引或配置变化应报错。`segments.jsonl`和JSON元数据通过临时文件原子替换；进度缓存不当作最终文本交付。

## 验证含义

`verify`检查索引、时间顺序、有效范围、文本类型、来源一致性，并列出空文本及超过30秒的空白。字幕不要求从第0秒铺满到片尾：音乐或无发言段可以没有字幕，需结合内容判断空白。

ASR要求全部窗口覆盖音频至末尾，不允许静默漏段或重复时间窗口。空窗口可以是真正静音，但全片空文本属于失败。时长核验只是完整性检查，不代表文字准确；专名、数字和边界仍可能需复核。

达到`complete`且验证通过，才能报告该分P已采集。若还存在异常空白，应说明已完成范围及待复核处，不宣称人工精校。
