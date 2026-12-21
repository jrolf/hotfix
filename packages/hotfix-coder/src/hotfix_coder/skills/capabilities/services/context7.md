# Context7

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Fetch current library documentation for a coding task.

## Plans and no-cost tier

Context7 is no-cost to use with a rate limit. An account and key raise the limit.

## Getting a key

Key page: https://context7.com/dashboard

Sign in to the Context7 dashboard, create an API key, and copy it (it starts with `ctx7sk-`).

## Key names

`CONTEXT7_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `context7`. It sends one `GET` request to `https://context7.com/api/v2/context?libraryId=/vercel/next.js&query=routing` and expects status 200.

## How the agent uses it

Connection style: mcp. Allowed hosts: `context7.com`.

Through the Context7 MCP server when connected, which gives current library documentation. Or use `service_request` GET `/api/v2/context` with `libraryId` and `query`.

## Limits and costs

Without a key, limits are low. With a key, limits follow your plan.

## Troubleshooting

A 401 means the key is wrong. An empty result usually means the `libraryId` is not indexed; search for the right id first.
