# Telegram AI Support Bot

A small, self-hosted Telegram support bot using long polling, SQLite conversation history, and an OpenAI-compatible Chat Completions endpoint. It uses only Python's standard library.

## Features
- /start, /help, /health, and /forget commands.
- Per-chat SQLite conversation history, limited to 12 messages.
- OpenAI-compatible API endpoint configured by the customer.
- Bounded polling retry and message splitting at Telegram's 4096-character limit.
- Docker container runs as a non-root user and persists SQLite data in a named volume.

## Requirements
- Docker Engine and Docker Compose plugin.
- Telegram bot token from @BotFather.
- API key and model ID from an OpenAI-compatible model provider. The customer owns and pays for this API.

## Install
1. Copy .env.example to .env.
2. Fill in TELEGRAM_BOT_TOKEN, LLM_API_KEY, LLM_BASE_URL and LLM_MODEL.
3. Review LLM_SYSTEM_PROMPT and align it with the business's approved support policy.
4. Check config and start:
   ```bash
   docker compose run --rm support-bot python -I /app/bot.py --check-config
   docker compose up -d --build
   docker compose logs -f support-bot
   ```

The service exposes no inbound port. It makes outbound requests to Telegram and the model endpoint.

## Configuration
| Variable | Required | Purpose |
| --- | --- | --- |
| TELEGRAM_BOT_TOKEN | Yes | Token from @BotFather |
| LLM_API_KEY | Yes | Customer model API key |
| LLM_BASE_URL | Yes | OpenAI-compatible API base URL |
| LLM_MODEL | Yes | Model identifier |
| LLM_ALLOW_HTTP | No | Set true only for a trusted private HTTP endpoint |
| LLM_SYSTEM_PROMPT | No | Approved support instructions |
| POLL_TIMEOUT_SECONDS | No | Long poll timeout, 1-50 seconds |
| DATABASE_PATH | No | Defaults to /app/data/history.sqlite3 |
| LOG_LEVEL | No | Defaults to INFO |

Never commit .env or put secrets in source code. Conversation text is stored in SQLite; protect the Docker volume and set an appropriate retention policy. /forget clears a chat's saved history. A crash around Telegram update acknowledgement can cause an update to be processed again, so this version does not guarantee exactly-once model billing.

The model is not a source of truth for prices, inventory, order state, refunds, or policies. Connect verified business systems before enabling such actions. Review your model provider's data-retention terms before sending customer conversations.

## Tests
Run `python -I tests/run_tests.py`. The test suite uses fakes and does not call Telegram or a model provider.
