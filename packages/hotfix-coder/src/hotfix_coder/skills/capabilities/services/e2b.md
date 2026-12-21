# E2B

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Run code in a remote sandbox.

## Plans and no-cost tier

E2B gives new accounts a one-time credit on a no-cost Hobby tier. Pro adds longer sessions and more resources.

## Getting a key

Key page: https://e2b.dev/dashboard

Open the dashboard, go to the Keys section, create a key, and copy it (it starts with `e2b_`).

## Key names

`E2B_API_KEY`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `e2b`. It sends one `GET` request to `https://api.e2b.app/sandboxes` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.e2b.app`.

Use `service_request` against `api.e2b.app`: GET `/sandboxes` lists running sandboxes and POST `/sandboxes` starts one. Running code inside a sandbox uses the E2B SDK or the sandbox's own host, which needs a one-time host approval.

## Limits and costs

Sandboxes bill by run time and size. Session length is capped by plan.

## Troubleshooting

A 401 means the key is wrong. A 403 on creation can mean a plan limit on concurrent sandboxes.
