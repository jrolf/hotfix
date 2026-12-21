# Telegram

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Send and receive Telegram messages through a bot token.

## Plans and no-cost tier

Telegram bots are no-cost to create and to run.

## Getting a key

Key page: https://t.me/BotFather

Open Telegram and start a chat with BotFather. Send `/newbot`, choose a name and a username ending in `bot`, and BotFather replies with a token like `123456789:AA...`. Copy it.

## Key names

`TELEGRAM_BOT_TOKEN`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `telegram`. It sends one `GET` request to `https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getMe` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.telegram.org`.

The token belongs in the URL path, so Hotfix fills `{TELEGRAM_BOT_TOKEN}` in the registry URL for the test. For sending messages use `service_request` against `api.telegram.org` with POST and the path `/bot{TELEGRAM_BOT_TOKEN}/sendMessage`, a `chat_id`, and `text`.

## Limits and costs

About 30 messages per second overall and one message per second to a single chat. Bots can only message people who started a chat with them.

## Troubleshooting

A 401 means the token is wrong or revoked. A 403 means the user has not started the bot or has blocked it. Use BotFather `/revoke` to replace a leaked token.
