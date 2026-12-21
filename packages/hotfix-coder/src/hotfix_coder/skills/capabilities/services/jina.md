# Jina

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Fetch a page as clean Markdown. Fetching works without a key at a lower rate limit.

## Plans and no-cost tier

Jina gives new accounts a no-cost token allowance and also serves the Reader without a key at lower rate limits. Paid top-ups raise limits.

## Getting a key

Key page: https://jina.ai/api-dashboard

Open the API dashboard page, sign in, and copy the key shown at the top (it starts with `jina_`). Top up only if the no-cost allowance runs out.

## Key names

`JINA_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `jina`. It sends one `GET` request to `https://r.jina.ai/https://example.com` and expects status 200.

## How the agent uses it

Connection style: native. Allowed hosts: `r.jina.ai`, `api.jina.ai`.

Hotfix's built-in `web_fetch` tool uses the key to read pages as Markdown through `r.jina.ai`. Other Jina endpoints on `api.jina.ai` go through `service_request`.

## Limits and costs

Usage is metered in tokens. Without a key the Reader still works with a lower rate limit.

## Troubleshooting

A 401 means the key was copied incompletely. A 429 means the rate limit for your tier was hit; wait or top up.
