"""Collect Bilibili subtitles/audio; normalize provenance; verify collected data.

Collection uses only the Python standard library plus ffmpeg/ffprobe for audio.
ASR is a separate optional step; see transcribe_sensevoice.py.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid

VERSION = 1
BV = re.compile(r"BV[0-9A-Za-z]{10}")


def stamp():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, data):
    atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_jsonl(path, recover_tail=False):
    path = Path(path)
    if not path.exists():
        return []
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=True)
    rows = []
    for i, line in enumerate(lines):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            if not (recover_tail and i == len(lines) - 1 and not line.endswith("\n")):
                raise
            atomic_text(path, "".join(lines[:i]))
    if recover_tail and rows and lines and not lines[-1].endswith("\n"):
        atomic_text(path, "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    return rows


def fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def headers(url):
    result = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"}
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    cookie = os.environ.get("BILIBILI_COOKIE", "")
    if cookie and (host == "bilibili.com" or host.endswith(".bilibili.com")):
        result["Cookie"] = cookie
    return result


def fetch_json(url, attempts=3):
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers(url)), timeout=25) as response:
                return json.load(response)
        except Exception:
            if attempt + 1 == attempts:
                raise
            time.sleep(attempt + 1)


def api(endpoint, **query):
    data = fetch_json("https://api.bilibili.com" + endpoint + "?" + urllib.parse.urlencode(query))
    if data.get("code") != 0:
        raise RuntimeError(f"Bilibili API {data.get('code')}: {data.get('message', '')}")
    return data["data"]


def parse_input(value):
    value = value.strip()
    requested_page = None
    if value.startswith(("http://", "https://")):
        parsed = urllib.parse.urlsplit(value)
        host = (parsed.hostname or "").lower()
        if host in {"b23.tv", "www.b23.tv"}:
            with urllib.request.urlopen(urllib.request.Request(value, headers=headers(value)), timeout=25) as response:
                value = response.url
            parsed = urllib.parse.urlsplit(value)
            host = (parsed.hostname or "").lower()
        if host != "bilibili.com" and not host.endswith(".bilibili.com"):
            raise ValueError("Expected a Bilibili video URL, BV ID, or av ID")
        pages = urllib.parse.parse_qs(parsed.query).get("p")
        if pages:
            requested_page = int(pages[0])
            if requested_page < 1:
                raise ValueError("Page numbers start at 1")
        candidate = parsed.path.rstrip("/").split("/")[-1]
    else:
        candidate = value
    if BV.fullmatch(candidate):
        return {"bvid": candidate}, requested_page
    if re.fullmatch(r"av[0-9]+", candidate, re.IGNORECASE):
        return {"aid": int(candidate[2:])}, requested_page
    raise ValueError("No valid video identifier found")


def inspect_video(value):
    identity, requested_page = parse_input(value)
    data = api("/x/web-interface/view", **identity)
    pages = data["pages"]
    if requested_page is not None:
        pages = [p for p in pages if p["page"] == requested_page]
        if not pages:
            raise ValueError(f"Requested page {requested_page} does not exist")
    return {
        "schema_version": VERSION, "bvid": data["bvid"], "aid": data["aid"],
        "title": data["title"], "uploader": data["owner"]["name"],
        "uploader_mid": data["owner"]["mid"], "url": f"https://www.bilibili.com/video/{data['bvid']}/",
        "fetched_at": stamp(), "parts": [{"page": p["page"], "cid": p["cid"], "title": p["part"], "duration_seconds": p["duration"]} for p in pages],
    }


def choose_subtitle(items, language):
    def score(item):
        lan = item.get("lan", "").lower()
        wanted = language.lower()
        return (wanted == lan or wanted in lan.split("-"), not lan.startswith("ai-"))
    return max(items, key=score) if items else None


def normalize_subtitle(payload):
    segments = []
    for row in payload.get("body", []):
        text = row.get("content", "")
        start, end = float(row["from"]), float(row["to"])
        if not isinstance(text, str) or start < 0 or end <= start:
            raise ValueError("Malformed subtitle segment")
        segments.append({"index": len(segments), "start": start, "end": end, "text": text, "source": "subtitle", "timing_precision": "subtitle"})
    if not segments:
        raise ValueError("Subtitle body is empty")
    return segments


def save_segments(folder, metadata, rows):
    atomic_text(folder / "segments.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    atomic_json(folder / "metadata.json", metadata)
    # Validate before committing completion; media or model files alone never mean done.
    report = verify_part(folder)
    atomic_json(folder / "status.json", {"state": "complete", "source": metadata["source"]["type"], "updated_at": stamp(), "verification": report})


def probe_audio(path):
    process = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=60)
    return float(json.loads(process.stdout)["format"]["duration"])


def download_audio(streams, target, duration):
    if target.exists():
        if abs(probe_audio(target) - duration) <= 2:
            return
        raise ValueError("Cached audio has wrong duration; inspect it before using --refresh")
    ordered = sorted(streams, key=lambda s: (s["id"] != 30232, s["bandwidth"]))
    urls = []
    for stream in ordered:
        urls.extend([stream.get("baseUrl") or stream["base_url"], *(stream.get("backupUrl") or stream.get("backup_url", []))])
    last_error = None
    for url in urls[:6]:
        partial = target.with_suffix(".part.m4a")
        try:
            started = time.monotonic()
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers(url)), timeout=30) as response, partial.open("wb") as output:
                expected = int(response.headers.get("Content-Length", 0))
                count = 0
                while chunk := response.read(256 * 1024):
                    output.write(chunk)
                    count += len(chunk)
                    if time.monotonic() - started > 600:
                        raise TimeoutError("Audio download exceeded 10 minutes")
            if not count or (expected and count != expected):
                raise ValueError("Incomplete audio bytes")
            if abs(probe_audio(partial) - duration) > 2:
                raise ValueError("Downloaded audio is truncated or a preview")
            partial.replace(target)
            return
        except Exception as error:
            last_error = error
    raise RuntimeError(f"Audio unavailable after bounded attempts ({type(last_error).__name__})") from last_error


def collect_part(video, part, root, mode, language, refresh=False):
    folder = root / video["bvid"] / f"p{part['page']:03d}_{part['cid']}"
    folder.mkdir(parents=True, exist_ok=True)
    status_path = folder / "status.json"
    if not refresh and status_path.exists() and read_json(status_path).get("state") == "complete":
        old = read_json(folder / "metadata.json")
        # Reuse only a matching selection. Explicit audio mode is a request for media.
        if mode != "audio" and old.get("requested_language") == language and old.get("mode") == mode:
            verify_part(folder)
            return {"state": "complete", "cached": True, "path": str(folder.resolve())}
    metadata = {"schema_version": VERSION, "bvid": video["bvid"], "aid": video["aid"], "cid": part["cid"], "page": part["page"], "title": part["title"], "video_title": video["title"], "uploader": video["uploader"], "url": video["url"] + f"?p={part['page']}", "duration_seconds": part["duration_seconds"], "requested_language": language, "mode": mode, "fetched_at": stamp()}
    atomic_json(status_path, {"state": "collecting", "updated_at": stamp()})
    if mode != "audio":
        try:
            player = api("/x/player/v2", aid=video["aid"], cid=part["cid"])
            chosen = choose_subtitle(player.get("subtitle", {}).get("subtitles", []), language)
            if chosen:
                url = chosen["subtitle_url"]
                if url.startswith("//"):
                    url = "https:" + url
                payload = fetch_json(url)
                segments = normalize_subtitle(payload)
                metadata["source"] = {"type": "subtitle", "language": chosen.get("lan"), "label": chosen.get("lan_doc"), "subtitle_id": chosen.get("id"), "automatic": True if chosen.get("lan", "").startswith("ai-") else None, "provider_fields": {k: chosen[k] for k in ["ai_type", "ai_status", "type"] if k in chosen}}
                atomic_json(folder / "subtitle.raw.json", payload)
                save_segments(folder, metadata, segments)
                return {"state": "complete", "path": str(folder.resolve()), "source": "subtitle"}
            metadata["subtitle_status"] = "login_required" if player.get("need_login_subtitle") else "no_accessible_subtitle"
        except Exception as error:
            metadata["subtitle_status"] = "request_failed"
            metadata["subtitle_error_type"] = type(error).__name__
        if mode == "subtitles":
            atomic_json(folder / "metadata.json", metadata)
            atomic_json(status_path, {"state": "subtitle_unavailable", "reason": metadata["subtitle_status"], "updated_at": stamp()})
            return {"state": "subtitle_unavailable", "path": str(folder.resolve()), "reason": metadata["subtitle_status"]}
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("Audio fallback needs ffmpeg and ffprobe in PATH")
    playback = api("/x/player/playurl", bvid=video["bvid"], cid=part["cid"], fnval=4048, fnver=0, fourk=0)
    duration = playback["timelength"] / 1000
    if abs(duration - part["duration_seconds"]) > 2:
        raise ValueError("Playback duration differs from full part; may be a preview")
    metadata["duration_seconds"] = duration
    audio = folder / "audio.m4a"
    if refresh:
        # These are generated artifacts in this dedicated part directory only.
        for name in ["audio.m4a", "audio_16k.wav", "asr.config.json", "asr.progress.jsonl"]:
            (folder / name).unlink(missing_ok=True)
    download_audio(playback["dash"]["audio"], audio, duration)
    wav = folder / "audio_16k.wav"
    if not wav.exists():
        temporary = folder / "audio_16k.part.wav"
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(temporary)], check=True, timeout=max(120, duration))
        if abs(probe_audio(temporary) - duration) > 2:
            raise ValueError("Decoded audio duration mismatch")
        temporary.replace(wav)
    elif abs(probe_audio(wav) - duration) > 2:
        raise ValueError("Cached WAV duration mismatch")
    metadata["source"] = {"type": "audio", "file": audio.name, "decoded_file": wav.name}
    atomic_json(folder / "metadata.json", metadata)
    atomic_json(status_path, {"state": "audio_ready", "updated_at": stamp()})
    return {"state": "audio_ready", "path": str(folder.resolve()), "duration_seconds": duration}


def verify_part(folder):
    folder = Path(folder)
    metadata = read_json(folder / "metadata.json")
    rows = read_jsonl(folder / "segments.jsonl")
    if not rows:
        raise ValueError("No collected text segments")
    duration = metadata["duration_seconds"]
    previous_start = -1
    last_end = 0
    gaps = []
    empty = []
    for i, row in enumerate(rows):
        start, end = row["start"], row["end"]
        if row["index"] != i or not isinstance(row["text"], str) or start < 0 or start < previous_start or end <= start or end > duration + 2:
            raise ValueError(f"Invalid segment {i}")
        if row.get("source") != metadata["source"]["type"]:
            raise ValueError("Segment provenance disagrees with metadata")
        if start > last_end + 30:
            gaps.append([last_end, start])
        if not row["text"].strip():
            empty.append(i)
        if metadata["source"]["type"] == "asr" and abs(start - last_end) > .05:
            raise ValueError("ASR windows omit or overlap audio")
        previous_start, last_end = start, max(last_end, end)
    if duration - last_end > 30:
        gaps.append([last_end, duration])
    if metadata["source"]["type"] == "asr" and abs(last_end - duration) > 2:
        raise ValueError("ASR did not reach the audio end")
    if len(empty) == len(rows):
        raise ValueError("All recognized segments are empty")
    return {"segments": len(rows), "duration_seconds": duration, "last_end": last_end, "empty_segments": empty, "gaps_over_30s": gaps, "source": metadata["source"]["type"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ["inspect", "collect"]:
        child = sub.add_parser(name)
        child.add_argument("inputs", nargs="*")
        child.add_argument("--input-file", type=Path)
        if name == "collect":
            child.add_argument("--out", type=Path, required=True)
            child.add_argument("--mode", choices=["auto", "subtitles", "audio"], default="auto")
            child.add_argument("--language", default="zh")
            child.add_argument("--refresh", action="store_true")
    verifier = sub.add_parser("verify")
    verifier.add_argument("parts", nargs="+", type=Path)
    args = parser.parse_args(argv)
    if args.command == "verify":
        for folder in args.parts:
            print(json.dumps({"path": str(folder), **verify_part(folder)}, ensure_ascii=False))
        return 0
    inputs = list(args.inputs)
    if args.input_file:
        inputs.extend(s.strip() for s in args.input_file.read_text(encoding="utf-8-sig").splitlines() if s.strip() and not s.lstrip().startswith("#"))
    if not inputs:
        parser.error("Provide URLs/IDs or --input-file (one per line)")
    results, seen = [], set()
    for value in inputs:
        try:
            video = inspect_video(value)
            if args.command == "inspect":
                print(json.dumps(video, ensure_ascii=False))
                continue
            root = args.out.resolve()
            atomic_json(root / video["bvid"] / "video.json", video)
            for part in video["parts"]:
                key = (video["bvid"], part["cid"])
                if key in seen:
                    continue
                seen.add(key)
                try:
                    result = collect_part(video, part, root, args.mode, args.language, args.refresh)
                except Exception as error:
                    folder = root / video["bvid"] / f"p{part['page']:03d}_{part['cid']}"
                    result = {"state": "failed", "path": str(folder), "error_type": type(error).__name__, "error": str(error)}
                    atomic_json(folder / "status.json", {**result, "updated_at": stamp()})
                result.update(bvid=video["bvid"], cid=part["cid"], page=part["page"])
                results.append(result)
                print(json.dumps(result, ensure_ascii=False), flush=True)
        except Exception as error:
            result = {"state": "failed", "input": value, "error_type": type(error).__name__, "error": str(error)}
            results.append(result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.command == "collect":
        atomic_json(args.out.resolve() / "batch.json", {"schema_version": VERSION, "updated_at": stamp(), "items": results})
    return 1 if any(r["state"] in {"failed", "subtitle_unavailable"} for r in results) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
