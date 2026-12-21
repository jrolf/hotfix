# Hugging Face Hub

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Read models, datasets, and the signed-in Hugging Face account.

## Plans and no-cost tier

A no-cost account can create tokens and use the Hub and a limited amount of Inference. PRO and Enterprise raise limits.

## Getting a key

Key page: https://huggingface.co/settings/tokens

Open Settings, then Access Tokens, choose Create new token, pick Read (or a fine-grained token with only what you need), name it, and copy the token that starts with `hf_`.

## Key names

`HF_TOKEN`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `huggingface`. It sends one `GET` request to `https://huggingface.co/api/whoami-v2` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `huggingface.co`, `api-inference.huggingface.co`.

Use `service_request` against `huggingface.co`: GET `/api/models?search=QUERY`, GET `/api/datasets`, and GET `/api/whoami-v2` to confirm the account.

## Limits and costs

Hub API calls have rate limits per token. Inference calls use monthly credits.

## Troubleshooting

A 401 means the token is wrong or revoked. A 403 on a gated model means you must accept that model's terms on its page first.
