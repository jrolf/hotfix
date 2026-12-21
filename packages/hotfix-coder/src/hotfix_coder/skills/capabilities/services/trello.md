# Trello

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Read and update Trello boards, lists, and cards.

## Plans and no-cost tier

The Trello API is no-cost with any Trello account. Workspace plan limits apply to boards.

## Getting a key

Key page: https://trello.com/power-ups/admin

Open the Power-Ups admin page, create a new Power-Up (a name and your email are enough), open its API Key section to see the key, then use the Token link on that page to authorize and copy the token. Trello needs both values.

## Key names

`TRELLO_API_KEY`, `TRELLO_TOKEN`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `trello`. It sends one `GET` request to `https://api.trello.com/1/members/me?key={TRELLO_API_KEY}&token={TRELLO_TOKEN}` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.trello.com`.

Use `service_request` against `api.trello.com`. Hotfix adds `key` and `token` as the registry describes. Start with GET `/1/members/me/boards`.

## Limits and costs

Rate limits are 300 requests per 10 seconds per key and 100 per 10 seconds per token.

## Troubleshooting

A 401 invalid key or token means one of the two values is wrong. Both `TRELLO_API_KEY` and `TRELLO_TOKEN` must be stored.
