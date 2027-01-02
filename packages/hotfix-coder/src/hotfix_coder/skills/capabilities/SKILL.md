---
name: capabilities
trigger: Connect an outside service (GitHub, Brave Search, Jina, Telegram, Hugging Face and 18 more), get or store an API key, or test a key
---

# Capabilities

Use this skill when the user wants Hotfix to reach an outside service, asks how to get an API key, or pastes a key.

## Steps

1. Find the service in the table below and read its guide with `read_file` (the `services/` folder sits beside this file). Every guide has the same parts: what it unlocks, plans and no-cost tier, getting a key, key names, storing it, testing it, how the agent uses it, limits and costs, and troubleshooting.
2. Tell the user in plain words where to get the key. Give the key page from the guide.
3. Ask for the key with `request_secret` (name, purpose, key page). It opens a masked box. If the user pastes a key in chat instead, Hotfix replaces it with a reference like `hfx-secret-7F3A`. Use that reference from then on, never the value.
4. Save it with `store_secret` (reference and name). Then run `verify_integration` with the service id.
5. Use the service. For services with an MCP server or a native tool, use that. For the rest, call `service_request` with the service id, method, and path. Hotfix attaches the key and sends only to the hosts in the registry.

## Rules

- Never print, repeat, or write a key value. Refer to it by name or reference.
- Never put a reference or key in a shell command. Use `service_request` instead.
- Users can also add keys in Settings, Keys, or with /keys.
- If a service is not in the table, `service_request` asks the user to approve its host once.

## Services

| Service | Id | What it does | Guide |
| --- | --- | --- | --- |
| GitHub | `github` | Read repositories, issues, and pull requests, and act on them with a personal access token | `services/github.md` |
| Brave Search | `brave` | Web search with real organic results. This is the first key to add for web research | `services/brave.md` |
| Jina | `jina` | Fetch a page as clean Markdown. Fetching works without a key at a lower rate limit | `services/jina.md` |
| Hindsight | `hindsight` | Store and recall long-term memories for this agent | `services/hindsight.md` |
| ElevenLabs | `elevenlabs` | Turn text into speech, transcribe speech, and manage ElevenLabs voices | `services/elevenlabs.md` |
| Deepgram | `deepgram` | Transcribe speech with Deepgram Nova-3 | `services/deepgram.md` |
| Telegram | `telegram` | Send and receive Telegram messages through a bot token | `services/telegram.md` |
| Todoist | `todoist` | Read and update Todoist projects and tasks | `services/todoist.md` |
| Trello | `trello` | Read and update Trello boards, lists, and cards | `services/trello.md` |
| Linear | `linear` | Read and update Linear issues, projects, and comments | `services/linear.md` |
| AgentMail | `agentmail` | Give the agent its own email inbox | `services/agentmail.md` |
| Context7 | `context7` | Fetch current library documentation for a coding task | `services/context7.md` |
| Apify | `apify` | Run Apify actors and read their datasets | `services/apify.md` |
| OpenAlex | `openalex` | Search scholarly works, authors, and institutions | `services/openalex.md` |
| Browserbase | `browserbase` | Drive a remote browser session | `services/browserbase.md` |
| Composio | `composio` | Call connected apps through Composio tools | `services/composio.md` |
| Supadata | `supadata` | Fetch transcripts and metadata from video and the web | `services/supadata.md` |
| E2B | `e2b` | Run code in a remote sandbox | `services/e2b.md` |
| n8n | `n8n` | List and run workflows on an n8n instance | `services/n8n.md` |
| Hugging Face Hub | `huggingface` | Read models, datasets, and the signed-in Hugging Face account | `services/huggingface.md` |
| Firecrawl | `firecrawl` | Crawl and scrape sites into Markdown | `services/firecrawl.md` |
| Diffbot | `diffbot` | Extract structured data from a web page | `services/diffbot.md` |
