# Todoist

Written from the provider's public documentation. Date checked: 2026-12-20.

## What it unlocks

Read and update Todoist projects and tasks.

## Plans and no-cost tier

The Todoist REST API works on the no-cost plan. Some features such as reminders need a paid plan.

## Getting a key

Key page: https://app.todoist.com/app/settings/integrations/developer

Open Settings, Integrations, then the Developer tab, and copy the API token.

## Key names

`TODOIST_API_TOKEN`

## Storing it

Paste the key into the masked box when Hotfix opens it (the agent calls `request_secret`), or paste it in chat and Hotfix replaces it with a reference such as `hfx-secret-7F3A` before the model sees it, or open Settings, Keys, or type /keys, and use Add key. Then ask the agent to call `store_secret` with the reference and the name above. Never put a key in a shell command.

## Testing it

Call `verify_integration` with service `todoist`. It sends one `GET` request to `https://api.todoist.com/rest/v2/projects` and expects status 200.

## How the agent uses it

Connection style: http. Allowed hosts: `api.todoist.com`.

Use `service_request` against `api.todoist.com`: GET `/rest/v2/projects`, GET `/rest/v2/tasks`, POST `/rest/v2/tasks` with a `content` field.

## Limits and costs

Rate limits apply per user (several hundred requests per 15 minutes). No-cost plans cap projects and tasks.

## Troubleshooting

A 401 or 403 means the token is wrong or was reset. Resetting the token in Settings invalidates the old one.
