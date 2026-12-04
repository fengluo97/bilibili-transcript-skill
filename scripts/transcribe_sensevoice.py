"""Optional local CPU ASR backend with resumable, non-overlapping time windows."""
import argparse
import importlib.metadata
import json
import math
import os
from pathlib import Path
import sys

from bilibili_text import atomic_json, fingerprint, read_json, read_jsonl, save_segments, stamp, verify_part


def default_model_dir():
    override = os.environ.get("BILIBILI_TRANSCRIPT_CACHE_DIR")
    if override:
        cache = Path(override).expanduser()
    else:
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Caches"
        else:
            base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        cache = base / "bilibili-transcript-skill"
    return cache / "models" / "sensevoice"


def run_part(folder, recognizer, model_info, args, sf):
    metadata = read_json(folder / "metadata.json")
    wav = folder / "audio_16k.wav"
    audio, sample_rate = sf.read(wav, dtype="float32")
    if sample_rate != 16000 or audio.ndim != 1:
        raise ValueError("Expected mono 16 kHz WAV")
    duration = len(audio) / sample_rate
    if abs(duration - metadata["duration_seconds"]) > 2:
        raise ValueError("Audio duration disagrees with metadata")
    config = {**model_info, "audio_sha256": fingerprint(wav), "language_requested": args.language, "window_seconds": args.window_seconds, "sample_rate": sample_rate}
    config_file = folder / "asr.config.json"
    progress = folder / "asr.progress.jsonl"
    if args.refresh:
        progress.unlink(missing_ok=True)
        config_file.unlink(missing_ok=True)
    if config_file.exists() and read_json(config_file) != config:
        raise ValueError("ASR input/model/settings changed; inspect artifacts, then rerun with --refresh")
    atomic_json(config_file, config)
    count = math.ceil(duration / args.window_seconds)
    done = {}
    for row in read_jsonl(progress, recover_tail=True):
        i = row["index"]
        if i in done or not isinstance(i, int) or not 0 <= i < count or not isinstance(row["text"], str):
            raise ValueError("Invalid cached ASR window")
        if abs(row["start"] - i * args.window_seconds) > .05 or abs(row["end"] - min((i+1)*args.window_seconds, duration)) > .05:
            raise ValueError("Cached ASR window has different timing")
        done[i] = row
    status = folder / "status.json"
    atomic_json(status, {"state": "recognizing", "windows_done": len(done), "windows_total": count, "updated_at": stamp()})
    pending = [i for i in range(count) if i not in done]
    with progress.open("a", encoding="utf-8") as output:
        for offset in range(0, len(pending), args.batch_size):
            indices = pending[offset:offset+args.batch_size]
            streams = []
            for i in indices:
                start, end = i*args.window_seconds, min((i+1)*args.window_seconds, duration)
                stream = recognizer.create_stream()
                stream.accept_waveform(sample_rate, audio[int(start*sample_rate):int(end*sample_rate)])
                streams.append(stream)
            recognizer.decode_streams(streams)
            for i, stream in zip(indices, streams):
                row = {"index": i, "start": i*args.window_seconds, "end": min((i+1)*args.window_seconds, duration), "text": stream.result.text, "source": "asr", "timing_precision": "window"}
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
                done[i] = row
            output.flush()
            atomic_json(status, {"state": "recognizing", "windows_done": len(done), "windows_total": count, "updated_at": stamp()})
            print(json.dumps({"path": str(folder), "windows_done": len(done), "windows_total": count}, ensure_ascii=False), flush=True)
    if set(done) != set(range(count)):
        raise ValueError("ASR did not process every window")
    metadata["duration_seconds"] = duration
    metadata["source"] = {"type": "asr", **config, "timing_precision": "window", "language_detected": None}
    save_segments(folder, metadata, [done[i] for i in range(count)])
    return verify_part(folder)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--root", type=Path)
    group.add_argument("--part", type=Path)
    parser.add_argument("--model-dir", type=Path, default=default_model_dir())
    parser.add_argument("--language", default="zh", choices=["zh", "auto", "en", "ja", "ko", "yue"])
    parser.add_argument("--window-seconds", type=int, default=30, choices=range(5, 61))
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    if args.threads < 1 or args.batch_size < 1:
        parser.error("Threads and batch size must be positive")
    if args.part:
        if not (args.part / "metadata.json").is_file():
            parser.error("--part must contain metadata.json")
        parts = [args.part.resolve()]
    else:
        parts = sorted(p.parent for p in args.root.resolve().glob("BV*/p*/metadata.json"))
    parts = [p for p in parts if read_json(p / "metadata.json").get("source", {}).get("type") in {"audio", "asr"}]
    if not parts:
        print(json.dumps({"state": "no_audio_parts", "message": "No audio parts require this ASR backend"}))
        return 0
    import sherpa_onnx
    import soundfile as sf
    model = args.model_dir / "model.int8.onnx"
    tokens = args.model_dir / "tokens.txt"
    model_info = {"backend": "sherpa-onnx-sensevoice", "backend_version": importlib.metadata.version("sherpa-onnx"), "model_sha256": fingerprint(model), "tokens_sha256": fingerprint(tokens)}
    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(model=str(model), tokens=str(tokens), num_threads=args.threads, language=args.language, use_itn=True, provider="cpu")
    failures = 0
    for folder in parts:
        try:
            report = run_part(folder, recognizer, model_info, args, sf)
            print(json.dumps({"path": str(folder), "state": "complete", **report}, ensure_ascii=False), flush=True)
        except Exception as error:
            failures += 1
            result = {"state": "failed", "error_type": type(error).__name__, "error": str(error), "updated_at": stamp()}
            atomic_json(folder / "status.json", result)
            print(json.dumps({"path": str(folder), **result}, ensure_ascii=False), flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
