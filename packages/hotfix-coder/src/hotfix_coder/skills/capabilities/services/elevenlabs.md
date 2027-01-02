# ElevenLabs

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Turn text into speech, transcribe speech, and manage ElevenLabs voices.

## Plans and no-cost tier

A no-cost plan includes a monthly character allowance for speech. Paid plans add characters, voices, and commercial use.

## Getting a key

Key page: https://elevenlabs.io/app/settings/api-keys

Sign in, open Settings, then API Keys, choose Create API Key, name it, restrict its permissions if you wish, and copy the key.

## Key names

`ELEVENLABS_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `elevenlabs`. It sends one `GET` request to `https://api.elevenlabs.io/v1/user` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.elevenlabs.io`.

Use `service_request` with POST `/v1/text-to-speech/VOICE_ID` to create speech and GET `/v1/voices` to list voices. Responses that are audio cannot be shown as text, so ask for a saved file only when a tool for that exists.

## Limits and costs

Speech is billed in characters against the monthly allowance. No-cost accounts have a concurrency limit.

## Troubleshooting

A 401 means the key is wrong or lacks the permission. A 422 means the request body is malformed. A quota error means the monthly characters are used up.
