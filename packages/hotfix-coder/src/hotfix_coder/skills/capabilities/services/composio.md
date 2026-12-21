# Composio

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Call connected apps through Composio tools.

## Plans and no-cost tier

Composio has a no-cost tier with a monthly tool-call allowance. Paid plans raise it.

## Getting a key

Key page: https://app.composio.dev

Sign in to the dashboard, open Settings, then API Keys, create a key, and copy it.

## Key names

`COMPOSIO_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `composio`. It sends one `GET` request to `https://backend.composio.dev/api/v3/toolkits/categories` and expects status 200.

## How the agent uses it

Connection style: mcp. Allowed hosts: `backend.composio.dev`.

Through the Composio MCP server when connected, which exposes many app integrations. Without MCP use `service_request` against `backend.composio.dev` and list toolkits first.

## Limits and costs

Tool calls count toward the plan allowance. Each connected app needs its own authorization in Composio.

## Troubleshooting

A 401 means the key is wrong. An error about a missing connection means that app has not been authorized in the dashboard.
