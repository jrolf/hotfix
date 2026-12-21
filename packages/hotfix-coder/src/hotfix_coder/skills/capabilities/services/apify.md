# Apify

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Run Apify actors and read their datasets.

## Plans and no-cost tier

A no-cost plan includes monthly platform credit. Paid plans raise it. Actors may add their own pricing.

## Getting a key

Key page: https://console.apify.com/account/integrations

Open Console, Settings, Integrations, and copy the personal API token (it starts with `apify_api_`).

## Key names

`APIFY_TOKEN`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `apify`. It sends one `GET` request to `https://api.apify.com/v2/users/me` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.apify.com`.

Use `service_request` against `api.apify.com`: GET `/v2/acts` to list Actors, POST `/v2/acts/ACTOR_ID/runs` with input to start one, then GET the run and dataset items.

## Limits and costs

Runs consume platform credit. Memory and run time set the cost. No-cost credit resets monthly.

## Troubleshooting

A 401 means the token is wrong. A 402 means the credit is used up. A 400 on a run usually means the Actor input is invalid.
