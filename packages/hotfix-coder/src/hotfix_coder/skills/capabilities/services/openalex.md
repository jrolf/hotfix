# OpenAlex

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Search scholarly works, authors, and institutions.

## Plans and no-cost tier

OpenAlex is no-cost and open. A no-cost API key gives a daily allowance, and paid plans offer more.

## Getting a key

Key page: https://openalex.org/settings/api

Open Settings on the OpenAlex site, find the API key section, create a key, and copy it.

## Key names

`OPENALEX_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `openalex`. It sends one `GET` request to `https://api.openalex.org/works?per-page=1` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.openalex.org`.

Use `service_request` GET against `api.openalex.org`: `/works`, `/authors`, `/sources`, with `search`, `filter`, and `per-page` as query values.

## Limits and costs

Daily request allowance depends on the plan. Page size is capped at 200 results.

## Troubleshooting

A 403 or 429 means the daily allowance is used. A 400 usually means a bad filter name.
