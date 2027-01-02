# Deepgram

Written from the provider's public documentation. Date checked: 2027-01-01.

## What it unlocks

Transcribe speech with Deepgram Nova-3.

## Plans and no-cost tier

A new Deepgram account includes starting credit. Paid usage is billed by audio duration after that credit is used.

## Getting a key

Key page: https://console.deepgram.com

Sign in, open the console, create an API key, and copy it. A Deepgram key is 40 hex characters, the same shape as a git commit id, so Hotfix does not match it by pattern.

## Key names

`DEEPGRAM_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `deepgram`. It sends one `GET` request to `https://api.deepgram.com/v1/projects` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.deepgram.com`.

Send the key as `Authorization: Token <key>`. For transcription use `service_request` against `api.deepgram.com` with POST and the path `/v1/listen?model=nova-3`. Composer dictation uses the same key.

## Limits and costs

Nova-3 is billed by audio duration. Keep clips short. Composer dictation stops at 120 seconds.

## Troubleshooting

A 401 means the key is wrong or missing. A 402 means the account is out of credit. Create a new key in the console if the old one was revoked.
