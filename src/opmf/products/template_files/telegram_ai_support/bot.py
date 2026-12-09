from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

LOGGER = logging.getLogger("support_bot")
TELEGRAM_API = "https://api.telegram.org"
MAX_TELEGRAM_TEXT = 4096


class ConfigurationError(ValueError):
    pass


class TelegramApiError(RuntimeError):
    pass


class AIProviderError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Config:
    telegram_token: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    system_prompt: str
    database_path: Path
    poll_timeout_seconds: int = 25

    @classmethod
    def from_env(cls) -> Config:
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        api_key = os.environ.get("LLM_API_KEY", "").strip()
        model = os.environ.get("LLM_MODEL", "").strip()
        base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").strip()
        prompt = os.environ.get("LLM_SYSTEM_PROMPT", "You are a reliable customer support assistant. Do not invent business facts.").strip()
        if not token or not api_key or not model or not prompt:
            raise ConfigurationError("TELEGRAM_BOT_TOKEN, LLM_API_KEY, LLM_MODEL and a system prompt are required")
        parsed = urlsplit(base_url)
        allow_http = os.environ.get("LLM_ALLOW_HTTP", "false").lower()
        if (
            not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or allow_http not in {"true", "false"}
            or (parsed.scheme != "https" and not (parsed.scheme == "http" and allow_http == "true"))
        ):
            raise ConfigurationError("LLM_BASE_URL must be HTTPS (HTTP requires explicit private-endpoint opt-in)")
        try:
            poll = int(os.environ.get("POLL_TIMEOUT_SECONDS", "25"))
        except ValueError:
            raise ConfigurationError("POLL_TIMEOUT_SECONDS must be an integer") from None
        if not 1 <= poll <= 50:
            raise ConfigurationError("POLL_TIMEOUT_SECONDS must be between 1 and 50")
        return cls(token, api_key, base_url.rstrip("/"), model, prompt, Path(os.environ.get("DATABASE_PATH", "/app/data/history.sqlite3")), poll)


class TelegramApi:
    def __init__(self, token: str, timeout_seconds: int = 45) -> None:
        self.base = f"{TELEGRAM_API}/bot{token}"
        self.timeout = timeout_seconds

    def call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        req = Request(f"{self.base}/{method}", data=json.dumps(payload or {}).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(req, timeout=self.timeout) as response:
                document = json.loads(response.read().decode())
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            raise TelegramApiError("Telegram API request failed") from None
        if not isinstance(document, dict) or document.get("ok") is not True:
            raise TelegramApiError("Telegram API returned an unsuccessful response")
        return document.get("result")

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        result = self.call("getUpdates", payload)
        if not isinstance(result, list):
            raise TelegramApiError("Invalid Telegram update response")
        return [item for item in result if isinstance(item, dict)]

    def webhook_url(self) -> str:
        value = self.call("getWebhookInfo")
        return value.get("url", "") if isinstance(value, dict) else ""

    def send_message(self, chat_id: int, text: str) -> None:
        self.call("sendMessage", {"chat_id": chat_id, "text": text})


class AIClient:
    def __init__(self, config: Config) -> None:
        self.key, self.url, self.model = config.llm_api_key, config.llm_base_url + "/chat/completions", config.llm_model

    def complete(self, messages: list[dict[str, str]]) -> str:
        req = Request(self.url, data=json.dumps({"model": self.model, "messages": messages, "temperature": 0.3}).encode(), headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"}, method="POST")
        try:
            with urlopen(req, timeout=45) as response:
                document = json.loads(response.read().decode())
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            raise AIProviderError("AI provider request failed") from None
        try:
            answer = document["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise AIProviderError("AI provider returned an unsupported response") from None
        if not isinstance(answer, str) or not answer.strip():
            raise AIProviderError("AI provider returned an empty response")
        return answer.strip()


class ConversationStore:
    def __init__(self, path: Path, limit: int = 12) -> None:
        self.path, self.limit = path, limit
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, role TEXT NOT NULL CHECK(role IN ('user','assistant')), content TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_messages_chat_id ON messages(chat_id, id)")

    def add(self, chat_id: int, role: str, content: str) -> None:
        if role not in {"user", "assistant"}:
            raise ValueError("invalid role")
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO messages(chat_id,role,content) VALUES (?,?,?)", (chat_id, role, content))
            db.execute("DELETE FROM messages WHERE chat_id=? AND id NOT IN (SELECT id FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?)", (chat_id, chat_id, self.limit))

    def recent(self, chat_id: int) -> list[dict[str, str]]:
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT role,content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, self.limit)).fetchall()
        return [{"role": role, "content": content} for role, content in reversed(rows)]

    def clear(self, chat_id: int) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))


def split_message(text: str, limit: int = MAX_TELEGRAM_TEXT) -> list[str]:
    if not text:
        return []
    if not 1 <= limit <= MAX_TELEGRAM_TEXT:
        raise ValueError("invalid Telegram message limit")
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit + 1)
        if cut < limit // 2:
            cut = remaining.rfind(" ", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


class SupportBot:
    def __init__(self, telegram: TelegramApi, ai: AIClient, store: ConversationStore, prompt: str) -> None:
        self.telegram, self.ai, self.store, self.prompt = telegram, ai, store, prompt

    def handle(self, update: dict[str, Any]) -> None:
        message = update.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("chat"), dict):
            return
        chat_id, text = message["chat"].get("id"), message.get("text")
        if not isinstance(chat_id, int) or not isinstance(text, str) or not text.strip():
            return
        content = text.strip()
        command = content.split(maxsplit=1)[0].split("@", 1)[0].lower()
        if command == "/start":
            self.send(chat_id, "Hello. Send a message and I will help with your support question.")
            return
        if command == "/help":
            self.send(chat_id, "Send a text message to ask a question. Use /forget to clear saved chat history.")
            return
        if command == "/health":
            self.send(chat_id, "The bot is running.")
            return
        if command == "/forget":
            self.store.clear(chat_id)
            self.send(chat_id, "This chat's saved conversation has been cleared.")
            return
        if content.startswith("/"):
            self.send(chat_id, "Unknown command. Use /help.")
            return
        history = self.store.recent(chat_id)
        self.store.add(chat_id, "user", content)
        try:
            answer = self.ai.complete([{"role": "system", "content": self.prompt}, *history, {"role": "user", "content": content}])
        except AIProviderError:
            self.send(chat_id, "The assistant is temporarily unavailable. Please try again later.")
            return
        self.store.add(chat_id, "assistant", answer)
        self.send(chat_id, answer)

    def send(self, chat_id: int, text: str) -> None:
        for part in split_message(text):
            self.telegram.send_message(chat_id, part)


def run() -> None:
    config = Config.from_env()
    telegram = TelegramApi(config.telegram_token, config.poll_timeout_seconds + 20)
    if telegram.webhook_url():
        raise ConfigurationError("A Telegram webhook is configured. Remove it before using long polling.")
    bot = SupportBot(telegram, AIClient(config), ConversationStore(config.database_path), config.system_prompt)
    offset: int | None = None
    backoff = 1
    LOGGER.info("Support bot started using long polling.")
    while True:
        try:
            updates = telegram.get_updates(offset, config.poll_timeout_seconds)
            backoff = 1
            for update in updates:
                update_id = update.get("update_id")
                if not isinstance(update_id, int):
                    continue
                try:
                    bot.handle(update)
                except (TelegramApiError, sqlite3.Error) as exc:
                    LOGGER.warning("Update failed (%s)", type(exc).__name__)
                    break
                offset = update_id + 1
        except KeyboardInterrupt:
            return
        except (TelegramApiError, OSError) as exc:
            LOGGER.warning("Polling failed (%s); retrying.", type(exc).__name__)
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-config", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper())
    try:
        config = Config.from_env()
        if args.check_config:
            print("Configuration is valid.")
            return 0
        run()
    except ConfigurationError as exc:
        LOGGER.error("Configuration error: %s", exc)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
