# Capabilities registry

This directory holds the Hotfix Coder service list. The harness never imports it. An interactive session receives two neutral settings: `skill_dirs` (this package's parent folder) and `credential_slots` (the secret names below).

[`services.json`](services.json) is the one list. Each entry has `id`, `name`, `tier`, `purpose`, `secrets`, `key_pattern`, `key_url`, `verify`, `connect`, `hosts`, and `guide`. [`SKILL.md`](SKILL.md) is the single catalog entry, and `services/<id>.md` holds one guide per service in a fixed template.

Priority services: GitHub, Brave Search, Jina, Hindsight, ElevenLabs, Telegram, Todoist, Trello, Linear.

Secondary services: AgentMail, Context7, Apify, OpenAlex, Browserbase, Composio, Supadata, E2B, n8n, Hugging Face Hub, Firecrawl, Diffbot.
