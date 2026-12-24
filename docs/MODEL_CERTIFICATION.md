# Model certification

A provider is connected only when it has a key, or is a local server, and at least one model that answered the wake question. Certifying a model always tests the plain request and all seven thinking levels in the same pass. Live calls are the only source of which levels a model has. The shipped catalog does not list them.

`hotfix_harness.certification` owns this path. Neo V7 setup, the found step, browser sign-in, `hotfix setup`, and the classic setup modal all call `connect_provider` or `certify_saved_model`. Nothing is written until a model answers.

## The rule

The seven levels are `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, and `max`. `none` is a real level sent to the provider. `NA` is the only word for "no level was certified". The old spelling `off` is accepted on input and rewritten to `none`.

A provider is certified only with a key (or a local server) and at least one functional model. If that model cannot be certified, the provider is not certified. A failed attempt writes nothing: no key, no provider row, and no model row.

A custom connection may be named. With no name, the label is the reduced address from `provider_label_from_url`: `openrouter.ai`, `z.ai`, `localhost:8000`.

## The eight calls

Certification sends the wake question through the same request builder real turns use. The prompt is unchanged:

```text
This is a simple test to see if you are awake. Answer this question with only your numeric response: 5 + 7 =
```

A reply passes only when its text contains `12`.

One plain request carries no thinking field. Seven more requests send `none` through `max`. The plain call is what separates `NA` (the model works, no level was accepted) from "not functional". Levels whose request is byte-identical are sent once. That reduction only affects on/off local servers, which list `none` and `medium`. When several levels share a request, the registered level prefers `medium`, then `high`, then `low`, then the lowest remaining level.

`none` that comes back with thinking is not certified. Each call uses the raw client, not the retry wrapper that strips a refused thinking field. A retryable failure is tried once more after a short pause.

On an existing install, the active model is certified in the background at launch, once per model, with a visible status line.

## The record

A successful certification writes this object onto the home model entry in `<HOTFIX_HOME>/models.json`:

```json
{
  "certification": {
    "at": 1797965769,
    "levels": ["low", "medium", "high"],
    "plain": true,
    "notes": {
      "none": "unsupported thinking level"
    }
  }
}
```

`levels` is in the seven-level order. `notes` maps each level that was not certified to a short reason. Interactive `thinking_levels` come only from this record. A home entry that only adds `certification` keeps the shipped `compat`, including an OpenRouter routing pin.

## The three wire rules

`thinking_wire_params` is the only writer of a level onto the wire.

- Qwen chat template (`compat.thinkingFormat == "qwen-chat-template"`): `chat_template_kwargs.enable_thinking` is false only for `none`.
- OpenRouter, or a native Anthropic, Gemini, or OpenAI Responses route: `none` sends `reasoning: {"enabled": false}`; any other level sends `reasoning: {"effort": "<level>"}`. Native adapters pass the level name unchanged.
- Everything else (Cerebras, Groq, DeepSeek, a custom cloud endpoint): `reasoning_effort` is the level, `none` included, plus `reasoning_format` when compat names one.

An interactive `NA` turn sends no thinking field.

## Commands

`/connections` in a session, and `hotfix connections` without a session, share one text surface:

```text
hotfix connections list
hotfix connections show openrouter/qwen/qwen4-35b-a3b
hotfix connections certify cerebras
hotfix connections certify cerebras/gpt-oss-120b
hotfix connections remove cerebras/gpt-oss-120b
hotfix connections remove cerebras
```

The first slash splits provider from model. The Neo V7 model picker shows a Thinking column, and offers Certify again and Remove. Remove asks once, then acts on the second press.

## Known limits

Hotfix Studio keeps its own save path and is not gated on certification yet.

A provider that silently ignores the thinking field will certify every level. Telling those apart needs behavior measurement.

A custom endpoint is assumed to take `reasoning_effort` unless its URL or compat names another dialect.

Eval native routes still map `minimal`, `xhigh`, and `max` onto the older effort scale. Interactive turns send the level name unchanged.
