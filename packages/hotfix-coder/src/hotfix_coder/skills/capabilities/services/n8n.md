# n8n

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

List and run workflows on an n8n instance.

## Plans and no-cost tier

n8n Cloud has a paid plan with a trial. Self-hosting is no-cost. The public API is available on paid cloud plans and on self-hosted installs.

## Getting a key

Key page: https://docs.n8n.io/api/authentication/

In your n8n instance open Settings, then n8n API, choose Create an API key, set a label and expiry, and copy it. Also note your instance address, such as `https://example.app.n8n.cloud`.

## Key names

`N8N_API_KEY`, `N8N_BASE_URL`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `n8n`. It sends one `GET` request to `{N8N_BASE_URL}/api/v1/workflows` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: none fixed (approve your own host once).

This service has two secrets: `N8N_API_KEY` and `N8N_BASE_URL`. The registry lists no fixed hosts, because each instance has its own, so the first `service_request` to your instance asks for a one-time approval of that host. Start with GET `/api/v1/workflows`.

## Limits and costs

Limits depend on your plan or your server. Executions count toward the cloud plan.

## Troubleshooting

A 401 means the key is wrong or expired. A connection error means the base URL is wrong or the API is turned off. Leave out a trailing slash in the base URL.
