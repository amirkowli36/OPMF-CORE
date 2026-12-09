# Instagram AI DM Support Bot

A self-hosted Instagram Direct support bot using Meta's official Instagram API with Instagram Login. It receives text-message webhooks, stores a bounded conversation history in SQLite, and replies through the Instagram Send API using a customer-owned OpenAI-compatible model endpoint. It uses only the Python standard library.

## Included

- Instagram webhook verification (GET /webhook) and signed event validation (POST /webhook).
- Instagram Login Send API on graph.instagram.com.
- Text DM handling, with sender echoes, duplicate message IDs, unsupported media, and wrong-account events ignored.
- Per-sender SQLite conversation history, limited to 12 messages.
- First-reply disclosure that the conversation is automated.
- /help and /forget text commands.
- 24-hour messaging-window enforcement for every reply.
- Durable webhook inbox with duplicate suppression.
- Interrupted sends are marked uncertain and are never automatically replayed.
- Docker image runs as a non-root user; persistent SQLite data uses a named volume.

## Requirements

- An Instagram Professional account (Business or Creator).
- A Meta developer app configured with the Instagram product and Instagram Login.
- An Instagram User access token with instagram_business_basic and instagram_business_manage_messages.
- The Instagram Professional account ID, Meta App Secret, and a random webhook verification token.
- A public HTTPS endpoint for the webhook. Terminate TLS with a reverse proxy or managed HTTPS ingress in front of this container.
- Docker Engine and the Docker Compose plugin.
- An OpenAI-compatible model-provider API key and model ID. The business owner supplies and pays for this API.

The Instagram Login API does not require a Facebook Page linked to the Instagram Professional account. Meta's current guide uses graph.instagram.com, the Instagram Professional account ID, an Instagram-scoped customer ID, and the Instagram User access token.

Official references:

- https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/messaging-api
- https://developers.facebook.com/documentation/business-messaging/instagram-messaging/webhooks
- https://developers.facebook.com/documentation/business-messaging/instagram-messaging/changelog

## Configure the Meta app

1. Create or select a Meta developer app and add the Instagram product with Instagram Login.
2. Connect the customer's Instagram Professional account through the Meta login flow and grant the required scopes.
3. Configure the app's Instagram Webhooks product to subscribe to the messages field.
4. Set the callback URL to https://YOUR_DOMAIN/webhook and the verify token to the value in META_WEBHOOK_VERIFY_TOKEN.
5. Configure the webhook subscription for the Instagram Professional account and publish the app as required by Meta.
6. For accounts outside your app's roles or businesses you do not own/manage, obtain the required Advanced Access and complete App Review. Standard Access is intended for accounts you own/manage or add to the app; some features may remain unavailable until Advanced Access is granted.

The app must be published to receive live Instagram webhook events. Review Meta's access-level and App Review requirements for the exact business onboarding path.

## Install

1. Copy .env.example to .env.
2. Fill in the four Meta values: META_INSTAGRAM_ACCESS_TOKEN, META_INSTAGRAM_ACCOUNT_ID, META_APP_SECRET, and META_WEBHOOK_VERIFY_TOKEN.
3. Fill in LLM_API_KEY and LLM_MODEL; use an OpenAI-compatible LLM_BASE_URL.
4. Replace BOT_DISCLOSURE with the appropriate disclosure in the business's language.
5. Configure a public HTTPS reverse proxy to forward /webhook to this container on port 8080. Do not expose the container over plain HTTP to the public internet.
6. Validate configuration and start:

   docker compose run --rm instagram-support python -I /app/bot.py --check-config
   docker compose up -d --build
   docker compose logs -f instagram-support

The container listens on port 8080. The public webhook URL must use HTTPS with a valid certificate; a reverse proxy or managed ingress should terminate TLS and forward traffic internally.

## Messaging policy enforced by this template

- A conversation must be initiated by the Instagram user. The bot does not scrape Instagram, log in with a customer's Instagram password, message followers proactively, or send marketing campaigns.
- Replies are sent only in response to a user message event and only inside a conservative 24-hour window measured from that message. Meta documents a possible extension up to 7 days for some Click-to-Direct ad conversations; v1 intentionally does not use that exception.
- The first automated reply includes BOT_DISCLOSURE. Configure it in the customer's language.
- Text DMs are supported. Media, comments, story replies, and unsupported message types are not processed by this template.
- Instagram text replies are limited to 1,000 UTF-8 bytes; longer model output is safely shortened.
- The app does not automatically retry a message after a possible outbound timeout. The inbox row is marked uncertain to avoid sending a duplicate reply or charging the model twice. Inspect the inbox_events table before any manual recovery.

## Configuration

| Variable | Required | Purpose |
| --- | --- | --- |
| META_INSTAGRAM_ACCESS_TOKEN | Yes | Instagram User access token |
| META_INSTAGRAM_ACCOUNT_ID | Yes | Professional account ID receiving DMs |
| META_APP_SECRET | Yes | Meta app secret used to validate webhook signatures |
| META_WEBHOOK_VERIFY_TOKEN | Yes | Random token used during webhook subscription verification |
| META_GRAPH_API_VERSION | No | Defaults to v27.0; must be a version such as v27.0 |
| LLM_API_KEY | Yes | Customer's model-provider key |
| LLM_BASE_URL | Yes | OpenAI-compatible API base URL |
| LLM_MODEL | Yes | Model identifier accepted by that endpoint |
| LLM_ALLOW_HTTP | No | Set true only for a trusted private model endpoint |
| BOT_DISCLOSURE | No | First-reply automation disclosure |
| LLM_SYSTEM_PROMPT | No | Business-specific support instructions |
| DATABASE_PATH | No | Defaults to /app/data/instagram.sqlite3 |
| BIND_HOST | No | Defaults to 0.0.0.0 |
| PORT | No | Defaults to 8080 |
| LOG_LEVEL | No | Defaults to INFO |

Never commit .env or place credentials in source code, generated order metadata, ZIP archives, or logs. Protect the SQLite volume as customer data and set a retention policy. The /forget command clears the current sender's saved conversation history.

## Runtime cost and limitations

The customer supplies and pays for their Meta app, account, hosting, and model API usage. OPMF does not contact Meta or the model provider while generating or validating this package. This v1 template is a single-account self-hosted baseline; it does not include OAuth onboarding, token refresh automation, a human agent inbox, media understanding, comments moderation, or automatic deployment to customer servers.

The test suite uses fake Meta and model clients. It does not send real DMs, require real tokens, or call external APIs.
