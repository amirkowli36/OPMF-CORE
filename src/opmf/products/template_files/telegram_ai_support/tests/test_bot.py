from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot import (
    AIProviderError,
    Config,
    ConfigurationError,
    ConversationStore,
    SupportBot,
    split_message,
)


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    def send_message(self, chat_id: int, text: str) -> None:
        self.sent.append((chat_id, text))


class FakeAI:
    def __init__(self, answer: str = "A useful answer.") -> None:
        self.answer = answer
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages)
        return self.answer


class FailingAI:
    def complete(self, messages: list[dict[str, str]]) -> str:
        raise AIProviderError("private details must not reach logs")


class BotTests(unittest.TestCase):
    def test_config_requires_credentials_and_https(self) -> None:
        environment = {
            "TELEGRAM_BOT_TOKEN": "test-token",
            "LLM_API_KEY": "test-key",
            "LLM_BASE_URL": "https://provider.example/v1",
            "LLM_MODEL": "test-model",
        }
        with patch.dict(os.environ, environment, clear=True):
            self.assertEqual(Config.from_env().llm_model, "test-model")
        with (
            patch.dict(
                os.environ,
                {**environment, "LLM_BASE_URL": "http://provider.example/v1"},
                clear=True,
            ),
            self.assertRaises(ConfigurationError),
        ):
            Config.from_env()

    def test_conversation_store_limits_and_clears_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ConversationStore(
                Path(directory) / "history.sqlite3",
                history_limit=3,
            )
            for index in range(5):
                store.add(42, "user", f"message-{index}")
            self.assertEqual(
                store.recent(42),
                [
                    {"role": "user", "content": "message-2"},
                    {"role": "user", "content": "message-3"},
                    {"role": "user", "content": "message-4"},
                ],
            )
            store.clear(42)
            self.assertEqual(store.recent(42), [])

    def test_support_command_does_not_call_ai(self) -> None:
        telegram = FakeTelegram()
        ai = FakeAI()
        with tempfile.TemporaryDirectory() as directory:
            bot = SupportBot(
                telegram,
                ai,
                ConversationStore(Path(directory) / "history.sqlite3"),
                "Support policy.",
            )
            bot.handle(
                {"message": {"chat": {"id": 9}, "text": "/health"}}
            )
        self.assertEqual(ai.calls, [])
        self.assertEqual(telegram.sent[0][0], 9)

    def test_text_message_calls_ai_and_stores_history(self) -> None:
        telegram = FakeTelegram()
        ai = FakeAI()
        with tempfile.TemporaryDirectory() as directory:
            store = ConversationStore(Path(directory) / "history.sqlite3")
            bot = SupportBot(telegram, ai, store, "Support policy.")
            bot.handle(
                {
                    "message": {
                        "chat": {"id": 9},
                        "text": "Where is my order?",
                    }
                }
            )
            self.assertEqual(telegram.sent, [(9, "A useful answer.")])
            self.assertEqual(len(ai.calls), 1)
            self.assertEqual(len(store.recent(9)), 2)

    def test_provider_failure_returns_safe_fallback(self) -> None:
        telegram = FakeTelegram()
        with tempfile.TemporaryDirectory() as directory:
            bot = SupportBot(
                telegram,
                FailingAI(),
                ConversationStore(Path(directory) / "history.sqlite3"),
                "Support policy.",
            )
            bot.handle(
                {"message": {"chat": {"id": 9}, "text": "Help"}}
            )
        self.assertIn("temporarily unavailable", telegram.sent[0][1])
        self.assertNotIn("private details", telegram.sent[0][1])

    def test_forget_command_clears_history(self) -> None:
        telegram = FakeTelegram()
        with tempfile.TemporaryDirectory() as directory:
            store = ConversationStore(Path(directory) / "history.sqlite3")
            store.add(9, "user", "old message")
            bot = SupportBot(telegram, FakeAI(), store, "policy")
            bot.handle({"message": {"chat": {"id": 9}, "text": "/forget"}})
            self.assertEqual(store.recent(9), [])
            self.assertIn("cleared", telegram.sent[0][1])

    def test_split_message_respects_telegram_limit(self) -> None:
        parts = split_message("word " * 1200)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(0 < len(part) <= 4096 for part in parts))


if __name__ == "__main__":
    unittest.main()
