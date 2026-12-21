# Hindsight

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Store and recall long-term memories for this agent.

## Plans and no-cost tier

Hindsight offers a hosted service with a no-cost starting tier and paid plans. Check the pricing page for current limits.

## Getting a key

Key page: https://docs.hindsight.vectorize.io/api-keys/

Open the Hindsight Cloud dashboard, go to API Keys (the docs page linked above shows the route), create a key, and copy it.

## Key names

`HINDSIGHT_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `hindsight`. It sends one `GET` request to `https://api.hindsight.ai/v1/default/banks` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.hindsight.ai`, `api.hindsight.vectorize.io`.

Use `service_request` against the Hindsight API host to list memory banks, retain facts, and recall them. Start with GET `/v1/default/banks`.

## Limits and costs

Limits depend on the plan. Memory writes and recalls count toward the plan allowance.

## Troubleshooting

A 401 means the key is wrong. A 404 usually means the bank name or API version in the path is wrong. Self-hosted installs use a different host and need approval for that host.
