"""Weeks 2-4 checks, no AI needed. Run: .venv/bin/python -m unittest discover tests"""
import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pymupdf as fitz
from PIL import Image

from smart_organizer import brain, daemon, extractor, storage


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        storage.DB_PATH = self.dir / ".db" / "history.db"

    def tearDown(self):
        self._tmp.cleanup()

    def test_extract_pdf_image_zip(self):
        pdf = self.dir / "doc.pdf"
        with fitz.open() as d:
            page = d.new_page()
            page.insert_textbox(page.rect + (36, 36, -36, -36), "Internet bill November " * 200)
            d.save(pdf)
        text = extractor.extract(pdf)["text"]
        self.assertTrue(text.startswith("Internet bill") and len(text) == extractor.MAX_CHARS)

        png = self.dir / "shot.png"
        Image.new("RGB", (3840, 2160), "red").save(png)
        thumb = Image.open(io.BytesIO(base64.b64decode(extractor.extract(png)["image"])))
        self.assertEqual(max(thumb.size), 512)

        self.assertEqual(extractor.extract(self.dir / "missing.bin"), {})

    def test_clean_blocks_path_escape(self):
        self.assertEqual(brain.clean("../../etc/passwd", "x", 80), "etcpasswd")
        self.assertEqual(brain.clean("  My Bill: Nov / 2026 ", "x", 80), "My_Bill_Nov_2026")
        self.assertEqual(brain.clean("..", "Other", 40), "Other")
        self.assertEqual(brain.clean(None, "Other", 40), "Other")

    def test_process_move_collision_undo(self):
        (self.dir / "Bills").mkdir()
        (self.dir / "Bills" / "Nov_Bill.pdf").write_text("already here")
        f = self.dir / "document(4).pdf"
        f.write_text("bill")
        fake = {"folder": "Bills", "filename": "Nov Bill", "summary": "fiber invoice"}
        with mock.patch.object(brain, "ask", return_value=fake):
            daemon.process(f)
        self.assertFalse(f.exists())
        self.assertEqual((self.dir / "Bills" / "Nov_Bill_1.pdf").read_text(), "bill")  # no overwrite

        storage.undo()
        self.assertEqual(f.read_text(), "bill")
        self.assertTrue(storage.was_undone(f))
        with mock.patch.object(brain, "ask") as ask:
            daemon.process(f)  # undone files are left alone
            ask.assert_not_called()

    def test_undo_removes_auto_created_folder(self):
        f = self.dir / "IMG_4920.png"
        f.write_text("x")
        storage.move(f, self.dir / "Screenshots", "Cat.png", "a cat")
        storage.undo()
        self.assertTrue(f.exists())
        self.assertFalse((self.dir / "Screenshots").exists())
        with self.assertRaises(LookupError):
            storage.undo()

    def test_ai_down_leaves_file(self):
        f = self.dir / "a.txt"
        f.write_text("hello")
        with mock.patch.object(brain, "ask", side_effect=brain.urllib.error.URLError("refused")):
            daemon.process(f)
        self.assertTrue(f.exists())

    def test_invented_date_removed(self):
        made_up = {"folder": "Notes", "filename": "Groceries_2023-10-05", "summary": ""}
        with mock.patch.object(brain, "ask", return_value=made_up):
            self.assertEqual(brain.classify(Path("a.txt"), {"text": "eggs"}, [])["filename"], "Groceries")
        real = {"folder": "Bills", "filename": "2026-11-02_Invoice", "summary": ""}
        with mock.patch.object(brain, "ask", return_value=real):
            self.assertEqual(brain.classify(Path("a.pdf"), {"text": "Date: 2026-11-02"}, [])["filename"],
                             "2026-11-02_Invoice")

    def test_id_numbers_redacted(self):
        leaky = {"folder": "IDs", "filename": "National_ID_1234567890",
                 "summary": "ID card no. 1234567890, phone +880 1712-345678, issued 2025-01-27."}
        with mock.patch.object(brain, "ask", return_value=leaky):
            r = brain.classify(Path("nid.pdf"), {"text": "issued 2025-01-27"}, [])
        self.assertEqual(r["filename"], "National_ID")
        self.assertEqual(r["summary"], "ID card no. [number], phone [number], issued 2025-01-27.")

    def test_falls_back_for_limited_providers(self):
        conn = {"base": "http://x/v1", "key": "", "model": "m"}
        bad = brain.urllib.error.HTTPError("u", 400, "bad request", {}, io.BytesIO(b"{}"))
        ok = {"choices": [{"message": {"content": '```json\\n{"folder": "Bills", "filename": "A", "summary": "s"}\\n```'}}]}
        sent = []

        def fake(url, key, body=None, timeout=180):
            sent.append(body)
            if body.get("response_format") is not None:
                raise bad  # provider supports neither json_schema nor json_object
            if any(part.get("type") == "image_url" for part in body["messages"][0]["content"]):
                raise bad  # text-only model
            return ok

        with mock.patch.object(brain, "_request", side_effect=fake):
            r = brain.classify(Path("shot.png"), {"image": "AAAA"}, [], conn)
        self.assertEqual((r["folder"], r["filename"]), ("Bills", "A"))
        self.assertNotIn("response_format", sent[-1])

    def test_retry_only_when_worth_it(self):
        f = self.dir / "a.txt"
        f.write_text("hello")
        down = brain.urllib.error.URLError("refused")
        bad_key = brain.urllib.error.HTTPError("u", 401, "no", {}, io.BytesIO(b"{}"))
        with mock.patch.object(brain, "ask", side_effect=down):
            self.assertTrue(daemon.process(f))  # AI not started yet: try again later
        with mock.patch.object(brain, "ask", side_effect=bad_key):
            self.assertFalse(daemon.process(f))  # wrong key won't fix itself
        self.assertIn("API key", brain.last_error)  # dashboard shows red even if listing models works
        from smart_organizer import web
        self.assertFalse(web.ai_status()["ok"])
        with mock.patch.object(brain, "ask", return_value={"folder": "Notes", "filename": "Hi", "summary": ""}):
            daemon.process(f)
        self.assertEqual(brain.last_error, "")

    def test_autostart_unit_survives_spaces(self):
        from smart_organizer import autostart
        unit = autostart.unit_text(["/mnt/all projects/.venv/bin/python", "-m", "smart_organizer", "run"])
        self.assertIn('ExecStart="/mnt/all projects/.venv/bin/python" "-m" "smart_organizer" "run"', unit)
        self.assertIn('"100%%"', autostart.unit_text(["100%"]))



class ModelListTest(unittest.TestCase):
    def test_only_usable_models_listed(self):
        ids = ["models/gemini-2.5-flash", "models/gemini-2.5-flash-image", "models/gemini-2.5-flash-preview-tts",
               "models/gemini-2.5-flash-native-audio-latest", "models/text-embedding-004", "models/imagen-4.0",
               "gpt-4.1-mini", "whisper-1", "meta-llama/llama-4-scout-17b-16e-instruct"]
        with mock.patch.object(brain, "_request", return_value={"data": [{"id": i} for i in ids]}):
            self.assertEqual(brain.list_models("http://x/v1", ""),
                             ["gpt-4.1-mini", "meta-llama/llama-4-scout-17b-16e-instruct", "models/gemini-2.5-flash"])
        with mock.patch.object(brain, "_request", return_value={"data": [{"id": "my-embed-model"}]}):
            self.assertEqual(brain.list_models("http://x/v1", ""), ["my-embed-model"])  # never empty


class DetectTest(unittest.TestCase):
    def test_finds_server_on_nearby_port_and_explains_refusals(self):
        def fake(url, key, body=None, timeout=180):
            if url.startswith("http://127.0.0.1:8090/v1/models"):
                return {"data": [{"id": "qwen"}]}
            raise brain.urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))

        with mock.patch.object(brain, "_request", side_effect=fake):
            conn = brain.resolve({"base": "", "key": "", "model": ""})
            self.assertEqual((conn["base"], conn["model"]), ("http://127.0.0.1:8090/v1", "qwen"))
            with self.assertRaises(brain.urllib.error.URLError) as cm:
                brain.resolve({"base": "http://127.0.0.1:11434/v1", "key": "", "model": ""})
            self.assertIn("nothing is running", brain.explain(cm.exception))


if __name__ == "__main__":
    unittest.main()
