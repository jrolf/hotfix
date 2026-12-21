# Browserbase

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Drive a remote browser session.

## Plans and no-cost tier

A no-cost plan has a small number of browser hours and one concurrent session. Paid plans raise both.

## Getting a key

Key page: https://www.browserbase.com/settings

Open the dashboard Settings, find the API Keys section, and copy the API key. Note the project id on the same page.

## Key names

`BROWSERBASE_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `browserbase`. It sends one `GET` request to `https://api.browserbase.com/v1/projects` and expects status 200.

## How the agent uses it

Connection style: mcp. Allowed hosts: `api.browserbase.com`, `www.browserbase.com`.

Through the Browserbase MCP server when connected. For sessions without MCP use `service_request` POST `/v1/sessions` with the `projectId`.

## Limits and costs

Billing is by browser time. Concurrent sessions are capped by plan.

## Troubleshooting

A 401 means the key is wrong. A 400 on session creation usually means the project id is missing or wrong.
