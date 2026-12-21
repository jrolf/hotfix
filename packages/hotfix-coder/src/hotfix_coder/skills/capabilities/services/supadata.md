# Supadata

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Fetch transcripts and metadata from video and the web.

## Plans and no-cost tier

A no-cost tier includes a small number of credits. Paid plans add credits and speed.

## Getting a key

Key page: https://dash.supadata.ai/organizations/api-key

Open the dashboard and its API Key page, then copy the key.

## Key names

`SUPADATA_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `supadata`. It sends one `GET` request to `https://api.supadata.ai/v1/me` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.supadata.ai`.

Use `service_request` against `api.supadata.ai`: GET `/v1/youtube/transcript` with `url`, or `/v1/web/scrape` with `url`. Check the docs for the current paths.

## Limits and costs

Each call costs credits. Transcripts of long videos cost more.

## Troubleshooting

A 401 means the key is wrong. A 402 or limit message means credits are used up.
