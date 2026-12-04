"""Prepare a verified SenseVoice model in a reusable cache, not in the skill."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from pathlib import Path
import shutil
import sys
import time
import urllib.request

from bilibili_text import fingerprint
from transcribe_sensevoice import default_model_dir

BASE = "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/"
FILES = {
    "model.int8.onnx": (239233841, "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
    "tokens.txt": (315894, "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"),
}


def valid(path, size, digest):
    return path.is_file() and path.stat().st_size == size and fingerprint(path) == digest


def fetch_range(name, start, end):
    for attempt in range(4):
        try:
            url = BASE + name + ("?download=true" if attempt % 2 else "")
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(request, timeout=15) as response:
                expected_range = f"bytes {start}-{end}/{FILES[name][0]}"
                full_file = start == 0 and end + 1 == FILES[name][0]
                range_ok = response.status == 206 and response.headers.get("Content-Range") == expected_range
                if not range_ok and not (response.status == 200 and full_file):
                    raise ValueError("Server returned the wrong byte range")
                chunks, began = [], time.monotonic()
                while chunk := response.read(64 * 1024):
                    chunks.append(chunk)
                    if time.monotonic() - began > 45:
                        raise TimeoutError("Range transfer exceeded 45 seconds")
            data = b"".join(chunks)
            if len(data) != end - start + 1:
                raise ValueError("Incomplete model range")
            return data
        except Exception:
            if attempt == 3:
                raise
            time.sleep(attempt + 1)


def prepare(out, source=None, check=False):
    out.mkdir(parents=True, exist_ok=True)
    for name, (size, digest) in FILES.items():
        target = out / name
        if valid(target, size, digest):
            print(f"Verified {name}", flush=True)
            continue
        if check:
            raise ValueError(f"Missing or invalid {target}")
        temporary = out / (name + ".tmp")
        if source:
            origin = source / name
            if not valid(origin, size, digest):
                raise ValueError(f"Local model does not match expected release: {origin}")
            shutil.copyfile(origin, temporary)
        else:
            parts = out / (".download-" + digest[:16])
            parts.mkdir(exist_ok=True)
            block = 512 * 1024
            jobs = [(i, start, min(start + block - 1, size - 1)) for i, start in enumerate(range(0, size, block))]
            def get_part(job):
                i, start, end = job
                path = parts / f"{i:05d}.part"
                if not path.exists() or path.stat().st_size != end-start+1:
                    data = fetch_range(name, start, end)
                    partial = path.with_suffix(".tmp")
                    partial.write_bytes(data)
                    partial.replace(path)
                return path
            with ThreadPoolExecutor(max_workers=6) as pool:
                futures = [pool.submit(get_part, job) for job in jobs]
                for n, future in enumerate(as_completed(futures), 1):
                    future.result()
                    if n % 20 == 0 or n == len(jobs):
                        print(f"{name}: {n}/{len(jobs)} blocks", flush=True)
            with temporary.open("wb") as output:
                for i, _, _ in jobs:
                    with (parts / f"{i:05d}.part").open("rb") as stream:
                        shutil.copyfileobj(stream, output)
        if not valid(temporary, size, digest):
            raise ValueError("Model checksum mismatch; keep it uncommitted and refetch invalid cached blocks")
        temporary.replace(target)
        print(f"Prepared and verified {target}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=default_model_dir())
    parser.add_argument("--from-dir", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    prepare(args.out, args.from_dir, args.check)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
