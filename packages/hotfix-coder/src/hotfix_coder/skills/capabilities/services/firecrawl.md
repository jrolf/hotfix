# Firecrawl

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Crawl and scrape sites into Markdown.

## Plans and no-cost tier

A no-cost tier includes one-time credits. Paid plans add monthly credits and more concurrency.

## Getting a key

Key page: https://www.firecrawl.dev/app/api-keys

Sign in to the dashboard and copy your API key from the home or API Keys page (it starts with `fc-`).

## Key names

`FIRECRAWL_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `firecrawl`. It sends one `GET` request to `https://api.firecrawl.dev/v2/team/credit-usage` and expects status 200.

## How the agent uses it

Connection style: mcp. Allowed hosts: `api.firecrawl.dev`.

Through the Firecrawl MCP server when connected. Otherwise use `service_request` POST `/v2/scrape` with a `url` body or POST `/v2/crawl`. Check the dashboard for the test call `/v2/team/credit-usage`.

## Limits and costs

Each scrape costs a credit and crawls cost one per page. Concurrency depends on plan.

## Troubleshooting

A 401 means the key is wrong. A 402 means credits are used up. A 429 means slow down.
