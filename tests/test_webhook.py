import base64
import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from app import api, config, database, line_service, main


class WebhookTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.settings = replace(
            config.settings,
            database_path=root / "app.db",
            upload_dir=root / "uploads",
            line_channel_secret="test-secret",
            line_channel_access_token="test-token",
        )
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (api, database, line_service, main):
            stack.enter_context(patch.object(module, "settings", self.settings))
        database.initialize_database()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def send(self, payload, signature=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if signature is None:
            signature = base64.b64encode(
                hmac.new(b"test-secret", body, hashlib.sha256).digest()
            ).decode("ascii")
        return self.client.post(
            "/webhook", content=body, headers={"x-line-signature": signature}
        )

    def event(self, message_id, message_type, **fields):
        return {
            "type": "message",
            "timestamp": 123456789,
            "source": {"type": "group", "groupId": "group-1", "userId": "user-1"},
            "message": {"id": message_id, "type": message_type, **fields},
        }

    def test_signature_verification_and_empty_validation_event(self):
        self.assertEqual(self.send({"events": []}).status_code, 200)
        self.assertEqual(self.send({"events": []}, signature="bad").status_code, 401)

    def test_text_is_stored_once_and_non_group_is_skipped(self):
        event = self.event("1", "text", text="測試文字 🏗️")
        direct_message = self.event("2", "text", text="private")
        direct_message["source"] = {"type": "user", "userId": "user-2"}
        payload = {"events": [event, direct_message]}
        self.assertEqual(self.send(payload).status_code, 200)
        self.assertEqual(self.send(payload).status_code, 200)
        with database.get_connection() as connection:
            rows = connection.execute("SELECT * FROM messages").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text_content"], "測試文字 🏗️")
        self.assertEqual(rows[0]["group_id"], "group-1")

    def test_media_is_downloaded_and_recorded(self):
        real_async_client = httpx.AsyncClient
        media = {
            "image-1": ("image/jpeg", b"sample-image"),
            "video-1": ("video/mp4", b"sample-video"),
            "file-1": ("application/pdf", b"sample-file"),
        }
        video_requests = 0

        def response_for(request):
            nonlocal video_requests
            message_id = request.url.path.split("/")[-2]
            if message_id == "video-1":
                video_requests += 1
                if video_requests == 1:
                    return httpx.Response(202)
            mime_type, content = media[message_id]
            return httpx.Response(200, headers={"content-type": mime_type}, content=content)

        def fake_client(*args, **kwargs):
            return real_async_client(
                transport=httpx.MockTransport(response_for),
                *args,
                **kwargs,
            )

        with patch.object(line_service.httpx, "AsyncClient", side_effect=fake_client), patch.object(
            line_service.asyncio, "sleep", new_callable=AsyncMock
        ):
            response = self.send({"events": [
                self.event("image-1", "image"),
                self.event("video-1", "video"),
                self.event("file-1", "file", fileName="report.pdf"),
            ]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(video_requests, 2)
        with database.get_connection() as connection:
            rows = connection.execute("SELECT * FROM messages").fetchall()
        self.assertEqual(len(rows), 3)
        for row in rows:
            mime_type, content = media[row["line_message_id"]]
            self.assertEqual(row["mime_type"], mime_type)
            self.assertEqual(row["file_size"], len(content))
            self.assertEqual((self.settings.upload_dir / row["file_path"]).read_bytes(), content)

    def test_same_photo_reuses_file_and_different_photo_does_not(self):
        real_async_client = httpx.AsyncClient

        def fake_client(*args, **kwargs):
            return real_async_client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(
                        200,
                        headers={"content-type": "image/jpeg"},
                        content=(b"other-photo" if "photo-c" in request.url.path else b"same-photo"),
                    )
                ),
                *args,
                **kwargs,
            )

        with patch.object(line_service.httpx, "AsyncClient", side_effect=fake_client):
            response = self.send({"events": [
                self.event("photo-a", "image"),
                self.event("photo-b", "image"),
                self.event("photo-c", "image"),
            ]})
        self.assertEqual(response.status_code, 200)
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT line_message_id, file_path, content_sha256 FROM messages ORDER BY line_message_id"
            ).fetchall()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["file_path"], rows[1]["file_path"])
        self.assertEqual(rows[0]["content_sha256"], rows[1]["content_sha256"])
        self.assertEqual(rows[0]["content_sha256"], hashlib.sha256(b"same-photo").hexdigest())
        self.assertNotEqual(rows[1]["file_path"], rows[2]["file_path"])
        self.assertEqual(len(list((self.settings.upload_dir / "images").iterdir())), 2)

    def test_existing_database_gets_hash_column(self):
        legacy_path = self.settings.database_path.parent / "legacy.db"
        schema = Path(database.__file__).with_name("schema.sql").read_text(encoding="utf-8")
        schema = schema.replace("    content_sha256 TEXT,\n", "")
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(schema)
        legacy_settings = replace(self.settings, database_path=legacy_path)
        with patch.object(database, "settings", legacy_settings):
            database.initialize_database()
            with database.get_connection() as connection:
                columns = [row["name"] for row in connection.execute("PRAGMA table_info(messages)")]
        self.assertIn("content_sha256", columns)


if __name__ == "__main__":
    unittest.main()
