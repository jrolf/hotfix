# Models, Providers, and Local Servers

Packaged catalogs live in `hotfix_harness/data/models.json` with OpenRouter presets, four direct cloud providers, and local OpenAI-compatible backends (MLX :8080, vLLM :8000, SGLang :30000, llama.cpp :8080, Ollama :11434) using `qwen-chat-template` compat for Qwen 3.8 and Qwen 4. The MLX row has provider id `mlx` and reads `MLX_API_KEY`, or a key from the script named by `HOTFIX_LOCAL_KEY_HELPER`. MLX and llama.cpp share the default port 8080, so give one of them another port if you run both. A setting saved under an earlier built-in MLX provider id is not migrated: reconnect it with Add Model Connection, Local Server.

## Routes

Every model Hotfix runs is a `(provider, model id)` pair. The provider decides the endpoint, the key slot, and the wire protocol (the catalog's `api` field):

| Provider id | Endpoint | Key slot | Wire protocol (`api`) |
| --- | --- | --- | --- |
| `openrouter` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | `openai-completions` (OpenRouter client with pinned routing) |
| `anthropic` | `https://api.anthropic.com` | `ANTHROPIC_API_KEY` | `anthropic-messages` (native adapter) |
| `google` | `https://generativelanguage.googleapis.com/v1beta` | `GEMINI_API_KEY` (a saved `GOOGLE_API_KEY` also works) | `google-generative-ai` (native adapter) |
| `openai` | `https://api.openai.com/v1` | `OPENAI_API_KEY` | `openai-responses` (native adapter) |
| `deepseek` | `https://api.deepseek.com/v1` | `DEEPSEEK_API_KEY` | `openai-completions` |
| local servers | `http://localhost:<port>/v1` | optional | `openai-completions` |

The three native adapters live in `hotfix_harness/native_chat.py`. They translate the harness's OpenAI-shape messages and tools into each provider's own API and back, so the agent loop, Stop, retries, streaming, and usage pricing behave the same on every route. OpenAI uses the Responses API rather than chat completions because GPT-6 models refuse function tools on chat completions whenever reasoning is in play. Each adapter keeps the provider's signed reasoning (Anthropic thinking blocks, Gemini thought signatures, OpenAI encrypted reasoning items) and sends it back inside a tool loop, which those providers require for reasoning to continue across tool calls.

OpenRouter catalog models carry a provider pin (`compat.openRouterRouting`, for example `{"only": ["primeintellect/fp8"], "allow_fallbacks": false}`). Hotfix sends it as OpenRouter's `provider` field, so the turn is served by exactly that provider and quantization or fails with OpenRouter's list of providers that do serve the model. The picker's Route column shows the pin, for example `OpenRouter (primeintellect/fp8)`. A model you add yourself on OpenRouter has no pin, and OpenRouter picks the provider for each request.

Any other OpenAI-compatible cloud (Z.ai, Groq, Together, a company gateway) is added as a custom endpoint: its provider id comes from the host (`api.z.ai` becomes `z-ai`) and its key slot from the id (`Z_AI_API_KEY`).

## Adding a model

Neo V7 and `hotfix setup` share one flow: a connection already usable on the machine is offered first, then choose Cloud API or Local, then the provider, then the key or server URL. Hotfix checks the connection live and lists the models that key or server can actually use, or you can type any model id. Only a working connection is saved: the model goes to `~/.hotfix/models.json` (merged per model with the packaged catalog, so adding one model never hides the rest) and the key to `~/.hotfix/secrets.json` (mode `0600`). When you add a model from inside a session, Hotfix then asks whether to switch to it now or keep the current model, and reopens the model picker on the new row.

## Switching models

In Neo V7, `Ctrl+P`, the model chip, the rail's model link, and Settings -> Model all open one picker listing the models your serving policy allows for providers that are set up (the route in use, a cloud provider with a saved key, or a local server saved during setup), with its route (`OpenRouter`, `Anthropic`, `Local :8080`), id, price, and context window. A setup that connected only Anthropic lists Anthropic models. The chip and the next model call read the same session config, so the provider on the chip is the provider the Strategist calls. Typing filters the list; a typed id that is not listed becomes a "Use:" row. `/model <id>` switches directly. Both resolve a typed id with the same rules:

1. `provider/model` when the head names a known provider (`anthropic/claude-sonnet-5-5`, `mlx/default`).
2. An exact id on the current provider stays on the current provider.
3. A bare id while on a local server stays on that server.
4. An id that exactly one catalog provider owns goes to that provider.
5. A vendor slug (`x-ai/grok-5`) while on a local server goes to OpenRouter.
6. Anything else stays on the current provider.

The model chip and the rail always show the active model: the short model id for a cloud route, and `local - <name>` for a local server. Settings -> Model adds the full route, marked `(local)` or `(cloud)`.

## Local serving policy

`disallowed_local_backends` and `allowed_local_ports` in `~/.hotfix/settings.json` bound which local servers Hotfix may use. The policy applies to the picker listing, to adding a connection, and to every switch, using the provider's resolved base URL, so a model on a forbidden port can be neither listed nor selected. A local server that answers `401` is probed at `/health` so setup can say "needs an API key" or "running, no model loaded" instead of failing silently.
