# Linear

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Read and update Linear issues, projects, and comments.

## Plans and no-cost tier

The Linear API is available on every plan, including no-cost.

## Getting a key

Key page: https://linear.app/settings/account/security

Open Settings, Account, Security and access, then Personal API keys, choose New API key, label it, and copy the key that starts with `lin_api_`.

## Key names

`LINEAR_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `linear`. It sends one `POST` request to `https://api.linear.app/graphql` and expects status 200.

## How the agent uses it

Connection style: mcp. Allowed hosts: `api.linear.app`.

Through the Linear MCP server when connected, or with `service_request` POST `/graphql` and a body such as `{"query": "{ viewer { id name } }"}`. Linear expects the raw key in the `Authorization` header with no `Bearer` prefix, which Hotfix handles.

## Limits and costs

Request and complexity limits apply per key. The response headers show what is left.

## Troubleshooting

A 400 with a GraphQL error means the query is wrong. A 401 means the key is wrong. Do not add `Bearer` to a personal key.
