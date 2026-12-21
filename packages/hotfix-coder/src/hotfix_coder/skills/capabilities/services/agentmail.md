# AgentMail

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Give the agent its own email inbox.

## Plans and no-cost tier

AgentMail has a no-cost tier with a small number of inboxes and a monthly email allowance. Paid plans add inboxes and custom domains.

## Getting a key

Key page: https://console.agentmail.to

Sign in to the AgentMail console, open API Keys, create a key, and copy it.

## Key names

`AGENTMAIL_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `agentmail`. It sends one `GET` request to `https://api.agentmail.to/v0/inboxes` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.agentmail.to`.

Use `service_request` against `api.agentmail.to`: GET `/v0/inboxes`, POST `/v0/inboxes` to create one, and send mail through the inbox messages path from the AgentMail docs.

## Limits and costs

The no-cost tier caps inboxes and monthly sends. Sending to many new recipients may need a confirmed domain.

## Troubleshooting

A 401 means the key is wrong. A 403 usually means the plan does not allow the action.
