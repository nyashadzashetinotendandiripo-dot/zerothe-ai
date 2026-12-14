from __future__ import annotations

import tempfile
import unittest
import io
import zipfile
from pathlib import Path

from core import attachments


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "workspace"
        self.workspace.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_magic_type_wins_over_declared_mime(self):
        self.assertEqual(attachments.classify(b"%PDF-1.7", "photo.bin", "image/jpeg"), ("pdf", "application/pdf"))
        self.assertEqual(attachments.classify(b"\x89PNG\r\n\x1a\n", "x.bin", ""), ("image", "image/png"))

    def test_ingest_is_safe_deduplicated_and_manifested(self):
        first = attachments.ingest(b"hello\nworld", "../notes.txt", "text/plain", self.workspace)
        second = attachments.ingest(b"hello\nworld", "different-name.txt", "text/plain", self.workspace)
        self.assertEqual(first["path"], second["path"])
        self.assertTrue(second["deduplicated"])
        self.assertIn("shared/uploads/", first["path"])
        self.assertIn("hello", attachments.manifest(first))

    def test_binary_files_are_stored_without_decoding(self):
        info = attachments.ingest(b"\x00\x01\x02", "archive.bin", "application/octet-stream", self.workspace)
        self.assertEqual(info["kind"], "binary")
        self.assertEqual(info["status"], "stored")

    def test_quota_rejects_large_workspace(self):
        old = attachments.MAX_UPLOADS_BYTES
        try:
            attachments.MAX_UPLOADS_BYTES = 2
            with self.assertRaises(attachments.AttachmentError):
                attachments.ingest(b"123", "x.txt", "text/plain", self.workspace)
        finally:
            attachments.MAX_UPLOADS_BYTES = old

    def test_archive_path_traversal_is_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../../escape.txt", "no")
        with self.assertRaises(attachments.AttachmentError):
            attachments.ingest(buf.getvalue(), "unsafe.zip", "application/zip", self.workspace)


if __name__ == "__main__":
    unittest.main()
