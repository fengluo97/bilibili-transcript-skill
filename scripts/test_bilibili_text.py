"""Offline behavior checks with synthetic identities and mocked video services.

All artifacts are created in temporary directories; no real video is a fixture.
"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bilibili_text as b
import transcribe_sensevoice as asr


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bilibili-skill-test-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def fixture(self, source="asr", duration=60):
        folder = self.root / "part"
        folder.mkdir()
        b.atomic_json(folder / "metadata.json", {"duration_seconds": duration, "source": {"type": source}})
        return folder

    def save_rows(self, folder, rows):
        b.atomic_text(folder / "segments.jsonl", "".join(json.dumps(r)+"\n" for r in rows))

    def test_tracked_url_preserves_part_and_rejects_other_site(self):
        identity, page = b.parse_input("https://www.bilibili.com/video/BV0000000001/?p=2&spm_id_from=unneeded")
        self.assertEqual((identity, page), ({"bvid": "BV0000000001"}, 2))
        self.assertEqual(b.parse_input("av12345"), ({"aid": 12345}, None))
        with self.assertRaises(ValueError):
            b.parse_input("https://example.org/video/BV0000000001")

    def test_select_all_parts_and_explicit_part(self):
        raw = {"bvid": "BV0000000001", "aid": 123, "title": "Lecture", "owner": {"name": "Uploader", "mid": 99}, "pages": [{"page": 1, "cid": 11, "part": "A", "duration": 60}, {"page": 2, "cid": 22, "part": "B", "duration": 90}]}
        with patch.object(b, "api", return_value=raw):
            self.assertEqual(len(b.inspect_video("BV0000000001")["parts"]), 2)
            self.assertEqual(b.inspect_video("https://www.bilibili.com/video/BV0000000001/?p=2")["parts"][0]["cid"], 22)
            with self.assertRaises(ValueError):
                b.inspect_video("https://www.bilibili.com/video/BV0000000001/?p=3")

    def test_complete_subtitle_keeps_original_and_does_not_need_audio(self):
        video = {"bvid": "BV0000000001", "aid": 123, "title": "Video", "uploader": "Uploader", "url": "https://www.bilibili.com/video/BV0000000001/"}
        part = {"page": 2, "cid": 22, "title": "Part B", "duration_seconds": 60}
        player = {"subtitle": {"subtitles": [{"lan": "en", "subtitle_url": "https://example.org/en"}, {"lan": "zh-CN", "lan_doc": "中文", "id": 7, "subtitle_url": "//example.org/zh"}]}}
        payload = {"body": [{"from": 2, "to": 5, "content": "原文不改"}]}
        with patch.object(b, "api", return_value=player), patch.object(b, "fetch_json", return_value=payload), patch.object(b, "download_audio") as download:
            result = b.collect_part(video, part, self.root, "auto", "zh")
        self.assertEqual(result["state"], "complete")
        folder = Path(result["path"])
        self.assertEqual(b.read_jsonl(folder/"segments.jsonl")[0]["text"], "原文不改")
        self.assertEqual(b.read_json(folder/"subtitle.raw.json"), payload)
        self.assertEqual(b.read_json(folder/"metadata.json")["source"]["language"], "zh-CN")
        download.assert_not_called()

    def test_login_required_is_not_reported_as_no_subtitles(self):
        video = {"bvid": "BV0000000001", "aid": 123, "title": "V", "uploader": "U", "url": "https://www.bilibili.com/video/BV0000000001/"}
        part = {"page": 1, "cid": 11, "title": "A", "duration_seconds": 60}
        with patch.object(b, "api", return_value={"need_login_subtitle": True, "subtitle": {"subtitles": []}}):
            result = b.collect_part(video, part, self.root, "subtitles", "zh")
        self.assertEqual((result["state"], result["reason"]), ("subtitle_unavailable", "login_required"))

    def test_no_subtitles_prepares_audio_without_claiming_text_is_done(self):
        video = {"bvid": "BV0000000001", "aid": 123, "title": "V", "uploader": "U", "url": "https://www.bilibili.com/video/BV0000000001/"}
        part = {"page": 1, "cid": 11, "title": "A", "duration_seconds": 60}
        folder = self.root/video["bvid"]/"p001_11"
        folder.mkdir(parents=True)
        (folder/"audio_16k.wav").write_bytes(b"stand-in")
        replies = [{"subtitle": {"subtitles": []}}, {"timelength": 60000, "dash": {"audio": []}}]
        with patch.object(b, "api", side_effect=replies), patch.object(b.shutil, "which", return_value="available"), patch.object(b, "download_audio"), patch.object(b, "probe_audio", return_value=60):
            result = b.collect_part(video, part, self.root, "auto", "zh")
        self.assertEqual(result["state"], "audio_ready")
        self.assertEqual(b.read_json(folder/"status.json")["state"], "audio_ready")
        self.assertFalse((folder/"segments.jsonl").exists())

    def test_preview_is_refused_before_download(self):
        video = {"bvid": "BV0000000001", "aid": 123, "title": "V", "uploader": "U", "url": "https://www.bilibili.com/video/BV0000000001/"}
        part = {"page": 1, "cid": 11, "title": "A", "duration_seconds": 600}
        with patch.object(b, "api", return_value={"timelength": 30000}), patch.object(b.shutil, "which", return_value="available"), patch.object(b, "download_audio") as download:
            with self.assertRaisesRegex(ValueError, "preview"):
                b.collect_part(video, part, self.root, "audio", "zh")
        download.assert_not_called()

    def test_missing_asr_window_fails_but_subtitle_silence_is_valid(self):
        folder = self.fixture()
        rows = [{"index": 0, "start": 0, "end": 20, "text": "First", "source": "asr"}, {"index": 1, "start": 30, "end": 60, "text": "Last", "source": "asr"}]
        self.save_rows(folder, rows)
        with self.assertRaisesRegex(ValueError, "omit or overlap"):
            b.verify_part(folder)
        b.atomic_json(folder/"metadata.json", {"duration_seconds": 60, "source": {"type": "subtitle"}})
        for row in rows:
            row["source"] = "subtitle"
        self.save_rows(folder, rows)
        self.assertEqual(b.verify_part(folder)["segments"], 2)

    def test_provenance_and_end_of_audio_are_verified(self):
        folder = self.fixture()
        rows = [{"index": 0, "start": 0, "end": 30, "text": "Partial", "source": "asr"}]
        self.save_rows(folder, rows)
        with self.assertRaisesRegex(ValueError, "reach the audio end"):
            b.verify_part(folder)
        rows[0].update(end=60, source="subtitle")
        self.save_rows(folder, rows)
        with self.assertRaisesRegex(ValueError, "provenance"):
            b.verify_part(folder)

    def test_only_truncated_tail_can_be_recovered(self):
        path = self.root/"progress.jsonl"
        path.write_text('{"index":0}\n{"index":', encoding="utf-8")
        self.assertEqual(b.read_jsonl(path, recover_tail=True), [{"index": 0}])
        self.assertTrue(path.read_text(encoding="utf-8").endswith("\n"))
        path.write_text('broken\n{"index":1}\n', encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            b.read_jsonl(path, recover_tail=True)

    def test_cookie_is_never_forwarded_to_audio_cdn(self):
        with patch.dict("os.environ", {"BILIBILI_COOKIE": "private-test-value"}):
            self.assertIn("Cookie", b.headers("https://api.bilibili.com/x/player/v2"))
            self.assertNotIn("Cookie", b.headers("https://upos.bilivideo.com/file"))
            self.assertNotIn("Cookie", b.headers("https://notbilibili.com/file"))


class ModelCacheTests(unittest.TestCase):
    def test_explicit_cache_overrides_host_and_os_settings(self):
        cache = Path("custom-cache")
        with patch.dict("os.environ", {"BILIBILI_TRANSCRIPT_CACHE_DIR": str(cache), "CODEX_HOME": "unused-agent-home", "LOCALAPPDATA": "unused-os-cache", "XDG_CACHE_HOME": "unused-xdg-cache"}, clear=True):
            self.assertEqual(asr.default_model_dir(), cache / "models" / "sensevoice")

    def test_platform_cache_locations_ignore_agent_home(self):
        home = Path("synthetic-home")
        cases = [
            ("win32", {"LOCALAPPDATA": "os-cache"}, Path("os-cache")),
            ("darwin", {}, home / "Library" / "Caches"),
            ("linux", {"XDG_CACHE_HOME": "xdg-cache"}, Path("xdg-cache")),
        ]
        for platform, environment, base in cases:
            with self.subTest(platform=platform), patch.object(asr.sys, "platform", platform), patch.object(asr.Path, "home", return_value=home), patch.dict("os.environ", {"CODEX_HOME": "unused-agent-home", **environment}, clear=True):
                self.assertEqual(asr.default_model_dir(), base / "bilibili-transcript-skill" / "models" / "sensevoice")

    def test_missing_or_empty_cache_settings_use_home_fallback(self):
        home = Path("synthetic-home")
        for platform, base in [("win32", home / "AppData" / "Local"), ("linux", home / ".cache")]:
            for environment in [{}, {"BILIBILI_TRANSCRIPT_CACHE_DIR": "", "LOCALAPPDATA": "", "XDG_CACHE_HOME": ""}]:
                with self.subTest(platform=platform, environment=environment), patch.object(asr.sys, "platform", platform), patch.object(asr.Path, "home", return_value=home), patch.dict("os.environ", environment, clear=True):
                    self.assertEqual(asr.default_model_dir(), base / "bilibili-transcript-skill" / "models" / "sensevoice")


if __name__ == "__main__":
    unittest.main()
