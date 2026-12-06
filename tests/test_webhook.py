import base64
import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from app import (
    api, config, conversation_service, database, line_service, main, name_service, names_api,
)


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
        for module in (api, conversation_service, database, line_service, main, name_service, names_api):
            stack.enter_context(patch.object(module, "settings", self.settings))
        self.auto_refresh = stack.enter_context(
            patch.object(api, "refresh_line_name", new_callable=AsyncMock)
        )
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

    def test_management_pages_have_no_key_form(self):
        for path in ("/", "/index.html", "/conversations"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn("LINE", response.text)
            self.assertNotIn("ADMIN_API_KEY", response.text)
            self.assertNotIn("key-form", response.text)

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
            "file-2": ("application/pdf", b"another-file"),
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

        newer_file = self.event("file-2", "file", fileName="notes.pdf")
        newer_file["timestamp"] += 1
        with patch.object(line_service.httpx, "AsyncClient", side_effect=fake_client), patch.object(
            line_service.asyncio, "sleep", new_callable=AsyncMock
        ):
            response = self.send({"events": [
                self.event("image-1", "image"),
                self.event("video-1", "video"),
                self.event("file-1", "file", fileName="report.pdf"),
                newer_file,
            ]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(video_requests, 2)
        with database.get_connection() as connection:
            rows = connection.execute("SELECT * FROM messages").fetchall()
        self.assertEqual(len(rows), 4)
        latest_file = self.client.get("/api/conversations/group-1/files?limit=1").json()
        older_file = self.client.get("/api/conversations/group-1/files?limit=1&offset=1").json()
        self.assertEqual(latest_file[0]["file_name"], "notes.pdf")
        self.assertEqual(older_file[0]["file_name"], "report.pdf")
        self.assertTrue(latest_file[0]["has_media"])
        self.assertEqual(self.client.get("/api/conversations/group-2/files").json(), [])
        self.assertEqual(self.client.get("/api/conversations/group-1/files?limit=101").status_code, 422)
        for row in rows:
            mime_type, content = media[row["line_message_id"]]
            self.assertEqual(row["mime_type"], mime_type)
            self.assertEqual(row["file_size"], len(content))
            self.assertEqual((self.settings.upload_dir / row["file_path"]).read_bytes(), content)
            media_url = f"/api/messages/{row['id']}/media"
            self.assertEqual(self.client.get(media_url).content, content)
        image_row = next(row for row in rows if row["message_type"] == "image")
        image_path = self.settings.upload_dir / image_row["file_path"]
        image_path.unlink()
        listed = self.client.get("/api/conversations/group-1/messages").json()
        self.assertFalse(next(item for item in listed if item["id"] == image_row["id"])["has_media"])
        with patch.object(line_service.httpx, "AsyncClient", side_effect=fake_client):
            self.assertEqual(self.send({"events": [self.event("image-1", "image")]}).status_code, 200)
        self.assertTrue(image_path.is_file())
        with database.get_connection() as connection:
            connection.execute(
                "UPDATE messages SET file_path = '../README.md' WHERE id = ?",
                (rows[0]["id"],),
            )
        self.assertEqual(
            self.client.get(
                f"/api/messages/{rows[0]['id']}/media",
            ).status_code,
            404,
        )

    def test_conversation_overview_uses_names_and_pagination(self):
        first = self.event("first", "text", text="earlier")
        second = self.event("second", "text", text="later")
        second["timestamp"] = 123456790
        other = self.event("other", "text", text="other group")
        other["source"]["groupId"] = "group-2"
        other["timestamp"] = 123456791
        self.send({"events": [first, second, other]})
        self.client.patch("/api/groups/group-1", json={"custom_name": "工地 A"})
        self.client.patch("/api/users/user-1", json={"custom_name": "主任"})
        group_response = self.client.get("/api/conversations")
        self.assertEqual(group_response.headers["cache-control"], "no-store")
        groups = group_response.json()
        self.assertEqual([group["id"] for group in groups], ["group-2", "group-1"])
        self.assertEqual(groups[1]["display_name"], "工地 A")
        self.assertEqual(groups[1]["message_count"], 2)
        self.assertEqual(groups[1]["last_preview"], "later")
        latest = self.client.get(
            "/api/conversations/group-1/messages?limit=1"
        ).json()
        older = self.client.get(
            "/api/conversations/group-1/messages?limit=1&offset=1"
        ).json()
        self.assertEqual(latest[0]["text_content"], "later")
        self.assertEqual(latest[0]["sender_name"], "主任")
        self.assertEqual(older[0]["text_content"], "earlier")
        matches = self.client.get("/api/conversations/group-1/search?q=earlier").json()
        self.assertEqual([item["text_content"] for item in matches], ["earlier"])
        self.assertEqual(self.client.get("/api/conversations/group-1/search?q=%25").json(), [])
        self.assertEqual(self.client.get("/api/conversations/group-1/search?q=").status_code, 422)
        self.assertEqual(
            self.client.get("/api/conversations/group-1/messages?limit=101").status_code,
            422,
        )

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

    def test_photo_wall_filters_groups_paginates_and_serves_thumbnail(self):
        image_data = BytesIO()
        Image.new("RGB", (800, 600), "green").save(image_data, format="JPEG")
        content = image_data.getvalue()
        real_async_client = httpx.AsyncClient

        def fake_client(*args, **kwargs):
            return real_async_client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, headers={"content-type": "image/jpeg"}, content=content)
                ),
                *args,
                **kwargs,
            )

        first = self.event("photo-a", "image")
        second = self.event("photo-b", "image")
        second["timestamp"] += 86400000
        other = self.event("photo-c", "image")
        other["source"]["groupId"] = "group-2"
        with patch.object(line_service.httpx, "AsyncClient", side_effect=fake_client):
            self.send({"events": [first, second, other, self.event("words", "text", text="hello")]})
        latest = self.client.get("/api/conversations/group-1/photos?limit=1").json()
        older = self.client.get("/api/conversations/group-1/photos?limit=1&offset=1").json()
        self.assertEqual(len(latest), 1)
        self.assertEqual(len(older), 1)
        self.assertGreater(latest[0]["line_timestamp"], older[0]["line_timestamp"])
        self.assertTrue(latest[0]["has_media"])
        self.assertEqual(self.client.get("/api/conversations/group-1/photos?limit=101").status_code, 422)
        response = self.client.get(f"/api/messages/{latest[0]['id']}/thumbnail")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        with Image.open(BytesIO(response.content)) as thumbnail:
            self.assertLessEqual(max(thumbnail.size), 400)
        self.assertEqual(self.client.get(f"/api/messages/{older[0]['id']}/thumbnail").content, response.content)
        group_two = self.client.get("/api/conversations/group-2/photos").json()[0]
        archive_url = "/api/conversations/group-1/photo-archive"
        ids = [latest[0]["id"], older[0]["id"]]
        self.assertEqual(
            self.client.patch(archive_url, json={"message_ids": ids, "archived": True}).json(),
            {"changed_count": 2},
        )
        approved = self.client.get("/api/conversations/group-1/approved-photos").json()
        self.assertEqual([item["id"] for item in approved], ids)
        self.assertTrue(all(item["is_archived"] for item in approved))
        annotation_url = f"/api/conversations/group-1/approved-photos/{ids[0]}"
        self.assertEqual(
            self.client.patch(annotation_url, json={"tags": ["  基礎工程  ", "鋼筋"], "note": "  一樓柱筋完成  "}).json(),
            {"tags": ["基礎工程", "鋼筋"], "note": "一樓柱筋完成"},
        )
        updated = self.client.get("/api/conversations/group-1/approved-photos").json()[0]
        self.assertEqual(updated["tags"], ["基礎工程", "鋼筋"])
        self.assertEqual(updated["note"], "一樓柱筋完成")
        self.assertEqual(self.client.patch(annotation_url, json={"tags": ["重複", "重複"], "note": ""}).status_code, 422)
        self.assertEqual(self.client.patch(annotation_url, json={"tags": ["過長" * 16], "note": ""}).status_code, 422)
        self.assertEqual(
            self.client.patch(f"/api/conversations/group-2/approved-photos/{ids[0]}", json={"tags": [], "note": ""}).status_code,
            404,
        )
        self.assertTrue(self.client.get("/api/conversations/group-1/photos").json()[0]["is_archived"])
        self.assertEqual(
            self.client.patch(archive_url, json={"message_ids": ids, "archived": True}).json(),
            {"changed_count": 0},
        )
        self.assertEqual(
            self.client.patch(archive_url, json={"message_ids": [ids[0]], "archived": False}).json(),
            {"changed_count": 1},
        )
        self.assertEqual(self.client.patch(annotation_url, json={"tags": [], "note": ""}).status_code, 404)
        self.assertEqual(
            self.client.patch(archive_url, json={"message_ids": [ids[0]], "archived": True}).json(),
            {"changed_count": 1},
        )
        restored = self.client.get("/api/conversations/group-1/approved-photos").json()[0]
        self.assertEqual(restored["tags"], ["基礎工程", "鋼筋"])
        self.assertEqual(restored["note"], "一樓柱筋完成")
        self.client.patch(archive_url, json={"message_ids": [ids[0]], "archived": False})
        self.assertEqual(
            self.client.patch(archive_url, json={"message_ids": [ids[0], group_two["id"]], "archived": True}).status_code,
            422,
        )
        self.assertEqual(
            [item["id"] for item in self.client.get("/api/conversations/group-1/approved-photos").json()],
            [ids[1]],
        )
        self.assertEqual(
            self.client.patch(archive_url, json={"message_ids": [ids[0], ids[0]], "archived": True}).status_code,
            422,
        )

    def test_existing_database_gets_hash_column(self):
        legacy_path = self.settings.database_path.parent / "legacy.db"
        schema = Path(database.__file__).with_name("schema.sql").read_text(encoding="utf-8")
        schema = schema.replace("    content_sha256 TEXT,\n", "")
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(schema)
            connection.execute("DROP TABLE photo_annotations")
            connection.execute("DROP TABLE names")
            connection.execute(
                "INSERT INTO messages (line_message_id, group_id, user_id, message_type, "
                "text_content, line_timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                ("old-message", "old-group", "old-user", "text", "hello", 1),
            )
        legacy_settings = replace(self.settings, database_path=legacy_path)
        with patch.object(database, "settings", legacy_settings):
            database.initialize_database()
            with database.get_connection() as connection:
                columns = [row["name"] for row in connection.execute("PRAGMA table_info(messages)")]
                names = {
                    (row["kind"], row["line_id"])
                    for row in connection.execute("SELECT kind, line_id FROM names")
                }
        self.assertIn("content_sha256", columns)
        self.assertEqual(names, {("group", "old-group"), ("user", "old-user")})
        with sqlite3.connect(legacy_path) as connection:
            self.assertIsNotNone(connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='approved_photos'"
            ).fetchone())
            self.assertIsNotNone(connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='photo_annotations'"
            ).fetchone())

    def test_names_are_discovered_renamed_and_reset(self):
        self.assertEqual(self.send({"events": [self.event("message-1", "text", text="hello")]}).status_code, 200)
        groups = self.client.get("/api/groups").json()
        users = self.client.get("/api/users").json()
        self.assertEqual(groups[0]["display_name"], "group-1")
        self.assertEqual(users[0]["display_name"], "user-1")
        self.assertEqual(self.auto_refresh.await_count, 2)

        renamed = self.client.patch(
            "/api/groups/group-1", json={"custom_name": "  工地群組  "}
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["display_name"], "工地群組")
        self.assertEqual(
            self.client.patch("/api/users/user-1", json={"custom_name": "王先生"}).json()["display_name"],
            "王先生",
        )
        self.assertEqual(
            self.client.patch("/api/groups/group-1", json={"custom_name": None}).json()["display_name"],
            "group-1",
        )
        self.assertEqual(
            self.client.patch("/api/groups/group-1", json={"custom_name": "  "}).status_code,
            422,
        )
        self.assertEqual(
            self.client.patch("/api/groups/group-1", json={}).status_code,
            422,
        )
        self.assertEqual(
            self.client.patch("/api/groups/missing", json={"custom_name": "x"}).status_code,
            404,
        )

    def test_line_names_can_be_refreshed_without_losing_custom_name(self):
        self.send({"events": [self.event("message-1", "text", text="hello")]})
        self.client.patch("/api/users/user-1", json={"custom_name": "主任"})
        real_async_client = httpx.AsyncClient

        def response_for(request):
            if request.url.path.endswith("/summary"):
                return httpx.Response(200, json={"groupName": "LINE 原始群名"})
            return httpx.Response(200, json={"displayName": "LINE 原始人名"})

        def fake_client(*args, **kwargs):
            return real_async_client(
                transport=httpx.MockTransport(response_for), *args, **kwargs
            )

        with patch.object(name_service.httpx, "AsyncClient", side_effect=fake_client):
            group = self.client.post("/api/groups/group-1/refresh")
            user = self.client.post("/api/users/user-1/refresh")
        self.assertEqual(group.status_code, 200)
        self.assertEqual(group.json()["display_name"], "LINE 原始群名")
        self.assertEqual(user.status_code, 200)
        self.assertEqual(user.json()["line_name"], "LINE 原始人名")
        self.assertEqual(user.json()["display_name"], "主任")
        reset = self.client.patch(
            "/api/users/user-1", json={"custom_name": None}
        )
        self.assertEqual(reset.json()["display_name"], "LINE 原始人名")


if __name__ == "__main__":
    unittest.main()
