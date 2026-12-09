from __future__ import annotations
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from bot import AIProviderError, Config, ConfigurationError, ConversationStore, SupportBot, split_message

class FakeTelegram:
    def __init__(self): self.sent = []
    def send_message(self, chat_id, text): self.sent.append((chat_id, text))
class FakeAI:
    def __init__(self): self.calls = []
    def complete(self, messages): self.calls.append(messages); return "Answer."
class BrokenAI:
    def complete(self, messages): raise AIProviderError("secret must not leak")

class BotTests(unittest.TestCase):
    def test_config(self):
        env = {"TELEGRAM_BOT_TOKEN":"test", "LLM_API_KEY":"test", "LLM_BASE_URL":"https://provider.test/v1", "LLM_MODEL":"test"}
        with patch.dict(os.environ, env, clear=True): self.assertEqual(Config.from_env().llm_model, "test")
        with patch.dict(os.environ, {**env, "LLM_BASE_URL":"http://provider.test/v1"}, clear=True):
            with self.assertRaises(ConfigurationError): Config.from_env()
    def test_store_limit_and_clear(self):
        with tempfile.TemporaryDirectory() as d:
            store = ConversationStore(Path(d) / "db.sqlite", 2)
            store.add(1, "user", "a"); store.add(1, "user", "b"); store.add(1, "user", "c")
            self.assertEqual([x["content"] for x in store.recent(1)], ["b", "c"])
            store.clear(1); self.assertEqual(store.recent(1), [])
    def test_command_does_not_call_ai(self):
        tg, ai = FakeTelegram(), FakeAI()
        with tempfile.TemporaryDirectory() as d:
            bot = SupportBot(tg, ai, ConversationStore(Path(d) / "db.sqlite"), "policy")
            bot.handle({"message":{"chat":{"id":1},"text":"/health"}})
        self.assertEqual(ai.calls, [])
    def test_message_calls_ai(self):
        tg, ai = FakeTelegram(), FakeAI()
        with tempfile.TemporaryDirectory() as d:
            store = ConversationStore(Path(d) / "db.sqlite")
            SupportBot(tg, ai, store, "policy").handle({"message":{"chat":{"id":1},"text":"Help"}})
            self.assertEqual(tg.sent, [(1, "Answer.")])
            self.assertEqual(len(store.recent(1)), 2)
    def test_provider_error_safe_fallback(self):
        tg = FakeTelegram()
        with tempfile.TemporaryDirectory() as d:
            SupportBot(tg, BrokenAI(), ConversationStore(Path(d) / "db.sqlite"), "policy").handle({"message":{"chat":{"id":1},"text":"Help"}})
        self.assertIn("temporarily unavailable", tg.sent[0][1])
        self.assertNotIn("secret", tg.sent[0][1])
    def test_split_message_limit(self):
        parts = split_message("word " * 1200)
        self.assertTrue(all(0 < len(part) <= 4096 for part in parts))

if __name__ == "__main__": unittest.main()
