from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from bot import (
    Config,
    InboxStore,
    IncomingMessage,
    InstagramMessagingClient,
    InstagramSupportApp,
    InstagramWebhookHTTPServer,
    extract_incoming_messages,
    truncate_utf8,
    verify_webhook_signature,
)


def make_config(path: Path) -> Config:
    return Config(
        instagram_access_token="test-instagram-token",
        instagram_account_id="17840000000000001",
        meta_app_secret="test-meta-app-secret",
        webhook_verify_token="test-webhook-verification-token",
        graph_api_version="v27.0",
        llm_api_key="test-model-key",
        llm_base_url="https://provider.example/v1",
        llm_model="test-model",
        system_prompt="Support policy.",
        bot_disclosure="This is an automated support assistant.",
        database_path=path,
        bind_host="127.0.0.1",
        port=0,
    )


def make_payload(message_id: str = "mid-001", timestamp_ms: int | None = None) -> dict:
    return {
        "object": "instagram",
        "entry": [
            {
                "id": "17840000000000001",
                "messaging": [
                    {
                        "sender": {"id": "17849999999999999"},
                        "recipient": {"id": "17840000000000001"},
                        "timestamp": timestamp_ms or int(time.time() * 1000),
                        "message": {"mid": message_id, "text": "Hello"},
                    }
                ],
            }
        ],
    }


class FakeInstagram:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_text(self, recipient_id: str, text: str) -> str:
        self.sent.append((recipient_id, text))
        return f"out-{len(self.sent)}"


class FakeAI:
    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages)
        return "A helpful support answer."


class WebhookTests(unittest.TestCase):
    def test_signature_verification_uses_raw_body_hmac(self) -> None:
        body = b'{"object":"instagram"}'
        secret = "app-secret"
        digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertTrue(verify_webhook_signature(body, f"sha256={digest}", secret))
        self.assertFalse(verify_webhook_signature(body, "sha256=" + "0" * 64, secret))

    def test_extractor_ignores_echo_wrong_account_and_non_text_events(self) -> None:
        payload = make_payload()
        events = payload["entry"][0]["messaging"]
        events.extend(
            [
                {
                    "sender": {"id": "17840000000000001"},
                    "recipient": {"id": "17840000000000001"},
                    "timestamp": int(time.time() * 1000),
                    "message": {"mid": "echo-1", "text": "echo", "is_echo": True},
                },
                {
                    "sender": {"id": "17849999999999998"},
                    "recipient": {"id": "17840000000000002"},
                    "timestamp": int(time.time() * 1000),
                    "message": {"mid": "wrong-account", "text": "ignored"},
                },
                {
                    "sender": {"id": "17849999999999997"},
                    "recipient": {"id": "17840000000000001"},
                    "timestamp": int(time.time() * 1000),
                    "message": {"mid": "photo-1", "attachments": [{"type": "image"}]},
                },
            ]
        )
        messages = extract_incoming_messages(payload, "17840000000000001")
        self.assertEqual([message.message_id for message in messages], ["mid-001"])

    def test_verify_challenge_requires_exact_token(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = InstagramSupportApp(
                make_config(Path(directory) / "inbox.sqlite3"),
                instagram=FakeInstagram(),  # type: ignore[arg-type]
                ai=FakeAI(),  # type: ignore[arg-type]
            )
            query = {
                "hub.mode": ["subscribe"],
                "hub.verify_token": ["test-webhook-verification-token"],
                "hub.challenge": ["challenge-123"],
            }
            self.assertEqual(app.verify_challenge(query), "challenge-123")
            query["hub.verify_token"] = ["wrong-token"]
            self.assertIsNone(app.verify_challenge(query))

    def test_http_webhook_verification_and_signed_event_ingestion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = InstagramSupportApp(
                make_config(Path(directory) / "inbox.sqlite3"),
                instagram=FakeInstagram(),  # type: ignore[arg-type]
                ai=FakeAI(),  # type: ignore[arg-type]
            )
            server = InstagramWebhookHTTPServer(("127.0.0.1", 0), app)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            connection = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                connection.request(
                    "GET",
                    "/webhook?hub.mode=subscribe"
                    "&hub.verify_token=test-webhook-verification-token"
                    "&hub.challenge=local-test",
                )
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), b"local-test")

                body = json.dumps(make_payload()).encode("utf-8")
                signature = hmac.new(
                    b"test-meta-app-secret",
                    body,
                    hashlib.sha256,
                ).hexdigest()
                connection.request(
                    "POST",
                    "/webhook",
                    body=body,
                    headers={
                        "Content-Type": "application/json",
                        "X-Hub-Signature-256": f"sha256={signature}",
                    },
                )
                response = connection.getresponse()
                result = json.loads(response.read().decode("utf-8"))
                self.assertEqual(response.status, 200)
                self.assertEqual(result["events_enqueued"], 1)
                self.assertIsNotNone(app.store.claim_next())
            finally:
                connection.close()
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


class InboxTests(unittest.TestCase):
    def test_duplicate_webhooks_are_enqueued_only_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = InboxStore(Path(directory) / "inbox.sqlite3")
            message = IncomingMessage(
                "same-mid",
                "17849999999999999",
                "Hello",
                int(time.time() * 1000),
            )
            self.assertTrue(store.enqueue(message))
            self.assertFalse(store.enqueue(message))
            self.assertIsNotNone(store.claim_next())
            self.assertIsNone(store.claim_next())

    def test_interrupted_send_is_marked_uncertain_not_replayed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = InboxStore(Path(directory) / "inbox.sqlite3")
            store.enqueue(
                IncomingMessage(
                    "uncertain-mid",
                    "17849999999999999",
                    "Hello",
                    int(time.time() * 1000),
                )
            )
            self.assertIsNotNone(store.claim_next())
            self.assertEqual(store.mark_interrupted_processing_uncertain(), 1)
            self.assertIsNone(store.claim_next())
            with sqlite3.connect(store.database_path) as database:
                status = database.execute(
                    "SELECT status FROM inbox_events WHERE message_id = ?",
                    ("uncertain-mid",),
                ).fetchone()[0]
            self.assertEqual(status, "uncertain")

    def test_expired_message_is_not_replied_to(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = make_config(Path(directory) / "inbox.sqlite3")
            instagram, ai = FakeInstagram(), FakeAI()
            app = InstagramSupportApp(config, instagram=instagram, ai=ai)  # type: ignore[arg-type]
            app.store.enqueue(
                IncomingMessage(
                    "old-mid",
                    "17849999999999999",
                    "A stale message",
                    int((time.time() - 25 * 60 * 60) * 1000),
                )
            )
            event = app.store.claim_next()
            assert event is not None
            app.process_event(event)
            self.assertEqual(instagram.sent, [])
            self.assertEqual(ai.calls, [])

    def test_first_reply_discloses_automation_and_saves_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = make_config(Path(directory) / "inbox.sqlite3")
            instagram, ai = FakeInstagram(), FakeAI()
            app = InstagramSupportApp(config, instagram=instagram, ai=ai)  # type: ignore[arg-type]
            message = IncomingMessage(
                "first-mid",
                "17849999999999999",
                "Where is my order?",
                int(time.time() * 1000),
            )
            app.store.enqueue(message)
            event = app.store.claim_next()
            assert event is not None
            app.process_event(event)
            self.assertEqual(len(instagram.sent), 1)
            self.assertTrue(instagram.sent[0][1].startswith(config.bot_disclosure))
            self.assertTrue(app.store.disclosure_sent(message.sender_id))
            self.assertEqual(len(app.store.recent(message.sender_id)), 2)

    def test_second_reply_does_not_repeat_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = make_config(Path(directory) / "inbox.sqlite3")
            instagram = FakeInstagram()
            app = InstagramSupportApp(
                config,
                instagram=instagram,  # type: ignore[arg-type]
                ai=FakeAI(),  # type: ignore[arg-type]
            )
            sender = "17849999999999999"
            app.store.mark_disclosure_sent(sender)
            app.store.enqueue(
                IncomingMessage(
                    "second-mid",
                    sender,
                    "Another question",
                    int(time.time() * 1000),
                )
            )
            event = app.store.claim_next()
            assert event is not None
            app.process_event(event)
            self.assertEqual(len(instagram.sent), 1)
            self.assertFalse(instagram.sent[0][1].startswith(config.bot_disclosure))

    def test_utf8_truncation_stays_within_instagram_limit(self) -> None:
        text = truncate_utf8("سلام " * 400, 1_000)
        self.assertLessEqual(len(text.encode("utf-8")), 1_000)


class SendApiTests(unittest.TestCase):
    def test_send_api_uses_instagram_login_endpoint_and_bearer_token(self) -> None:
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def read(self) -> bytes:
                return b'{"recipient_id":"17849999999999999","message_id":"out-mid"}'

        captured: dict[str, object] = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["method"] = request.get_method()
            captured["authorization"] = request.get_header("Authorization")
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse()

        with tempfile.TemporaryDirectory() as directory:
            client = InstagramMessagingClient(make_config(Path(directory) / "db.sqlite3"))
            with patch("bot.urllib.request.urlopen", fake_urlopen):
                result = client.send_text("17849999999999999", "Hello")

        self.assertEqual(result, "out-mid")
        self.assertEqual(
            captured["url"],
            "https://graph.instagram.com/v27.0/17840000000000001/messages",
        )
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["authorization"], "Bearer test-instagram-token")
        self.assertEqual(
            captured["body"],
            {
                "recipient": {"id": "17849999999999999"},
                "message": {"text": "Hello"},
            },
        )


if __name__ == "__main__":
    unittest.main()
