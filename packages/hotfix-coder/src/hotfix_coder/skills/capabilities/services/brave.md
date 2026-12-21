# Brave Search

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Web search with real organic results. This is the first key to add for web research.

## Plans and no-cost tier

The Search API has a no-cost plan with a small monthly query allowance and a one-query-per-second rate. Paid plans raise both. A card may be requested even for the no-cost plan.

## Getting a key

Key page: https://api-dashboard.search.brave.com/app/keys

Sign in at the API dashboard, choose Subscriptions, pick a plan (the no-cost one is enough to start), then open API Keys and use Add API Key. Copy the key shown once.

## Key names

`BRAVE_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `brave`. It sends one `GET` request to `https://api.search.brave.com/res/v1/web/search?q=hotfix&count=1` and expects status 200.

## How the agent uses it

Connection style: native. Allowed hosts: `api.search.brave.com`.

Hotfix's built-in `web_search` tool uses this key automatically. For other Brave endpoints use `service_request` against `api.search.brave.com`.

## Limits and costs

No-cost plan: about one request per second and a monthly cap. Check the dashboard for the current numbers. Paid plans bill per thousand queries.

## Troubleshooting

A 401 or 422 on the test means the key is missing or the plan is not subscribed. A 429 means slow down to one request per second.
