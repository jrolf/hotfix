# GitHub

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Read repositories, issues, and pull requests, and act on them with a personal access token.

## Plans and no-cost tier

GitHub No-cost covers personal access tokens for public and private repositories. Organization policies can limit token types.

## Getting a key

Key page: https://github.com/settings/tokens

Open Settings, Developer settings, Personal access tokens. Choose Fine-grained tokens, Generate new token, pick the repositories and the smallest permissions you need (for example Contents and Issues read), set an expiry, and copy the token that starts with `github_pat_`. Classic tokens start with `ghp_`.

## Key names

`GITHUB_TOKEN`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `github`. It sends one `GET` request to `https://api.github.com/user` and expects status 200.

## How the agent uses it

Connection style: mcp. Allowed hosts: `api.github.com`.

Through the GitHub MCP server when it is connected, or with `service_request` against `api.github.com` (for example GET `/repos/OWNER/NAME/issues`). Send an `Accept: application/vnd.github+json` style request by choosing the path only; Hotfix adds the `Authorization` header.

## Limits and costs

Authenticated requests get 5,000 calls per hour per user. Search endpoints are limited more tightly. API use is no-cost.

## Troubleshooting

A 401 means the token is wrong or expired. A 403 or 404 on a private repository means the token was not granted that repository. Regenerate with the right scope.
