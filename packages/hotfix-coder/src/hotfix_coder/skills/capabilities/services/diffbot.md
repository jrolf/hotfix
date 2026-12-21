# Diffbot

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Extract structured data from a web page.

## Plans and no-cost tier

A no-cost trial includes a limited number of credits. Paid plans add credits and rate limits.

## Getting a key

Key page: https://app.diffbot.com/get-started/

Sign in to the dashboard and copy the API token from the token section.

## Key names

`DIFFBOT_TOKEN`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `diffbot`. It sends one `GET` request to `https://api.diffbot.com/v4/account` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.diffbot.com`.

Use `service_request` against `api.diffbot.com`: GET `/v3/article` with `url` and `token`, or `/v4/account` to see usage. Hotfix passes the token as a `token` query value.

## Limits and costs

Each extraction costs credits. Calls per second depend on plan.

## Troubleshooting

A 401 means the token is wrong. A message about credits means the plan allowance is used up.
