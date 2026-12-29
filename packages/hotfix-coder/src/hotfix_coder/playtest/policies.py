"""The simulated person.

Three policies share one action dict: ``script``, ``persona``, and ``hybrid``.
A ``note`` does not touch the product. It is the person saying, in their own
words, that a moment was slow, confusing, or harder than it needed to be.
Those sentences are quoted later in the debrief. They are not scored.

The persona is a different model from the agent under test. ``complete_fn``
is injected so tests can hand back canned replies, and so the live call can
be a plain OpenAI-compatible chat completion. A live catalog call also asks
for a reasoning scratchpad. That scratchpad is stored. It is not an action.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request

from hotfix_coder.playtest.world import PlaytestError, rewrite_loopback


# The catalog persona model. A pin that names this model and omits reasoning
# still thinks on the pinned route. Any other model stays a plain completion
# until its own pin sets ``reasoning``. The key never lives in this dict.
CATALOG_PERSONA_MODEL = "deepseek/deepseek-v4.1-flash-1017"
_CATALOG_REASONING = {"effort": "medium"}
_CATALOG_PROVIDER = {"only": ["deepinfra/fp8"], "allow_fallbacks": False}
_CATALOG_MAX_TOKENS = 4096
_REASONING_CAP = 12000
_SECRET = re.compile(r"sk-[A-Za-z0-9_-]{8,}")


PERSONA_SYSTEM = """You are a person using the Hotfix Coder terminal app. You are not the agent.

Stay inside the brief. You only know what the observation shows, unless the brief says you can see the workspace.

When a step takes longer than it should, when you are unsure what to do next, when you work around the product, or when something worked but felt worse than it had to, emit a note before the next product action. Say what you expected and what you got.

Do not shrink the brief into a smaller task you think the app can already do. goal_met is only for when the thing you actually came for is done. If it cannot be done, stop stuck or confused.

The observation includes the painted screen as ``viewport`` and the text already in the box as ``composer_text``. Read those. If the box already holds the sentence you want to send, send it. Do not type that sentence again.

``recent_actions`` is your own memory of this session, oldest first. Do not redo a step it shows as done. Do not repeat an action that changed nothing.

Reply with one JSON object and nothing else. On every action include "impression": two or three sentences, what you see on the screen, what you expected, and what you are about to do. "why" stays one line. The object is one action:
{"action": "type", "text": "text to add to the draft", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "send", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "click", "match": "the words on screen you are clicking", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "hover", "match": "the words on screen you are pointing at", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "scroll", "direction": "up", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "press", "key": "escape", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "wait", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "paste_key", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "note", "text": "what felt slow, confusing, or harder than it needed to be", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}
{"action": "stop", "reason": "goal_met", "why": "one line", "impression": "what I see, what I expected, what I am about to do"}

``type`` adds to the draft and does not send. ``send`` presses Enter on the draft that is already in the box. ``scroll`` direction is ``up`` or ``down`` and moves the transcript. ``say`` is accepted and means replace the box with ``text``, then send. Prefer ``send`` when the draft is already what you want. ``wait`` sits until the screen changes or about 15 seconds pass. A wait does not use up an action. ``paste_key`` puts the key you already have into the field that has focus. Use it only when a key field is in front of you. Never type a key yourself. While a turn is running you may steer by typing and sending, or stop with escape. If ``reply_streaming`` is true, the reply is still being written. Do not call a partial sentence cut off.

Stop reasons you may choose: goal_met, stuck, confused, unsafe.
Click or hover only words that are painted in ``viewport``.
Do not assign a score. Do not talk about tests passing or failing.
"""


def persona_request_body(pin, messages):
    """Build the chat-completions body for one persona or writer call.

    Temperature stays 0.2. ``reasoning`` and ``provider`` are copied only
    when the pin sets them, so a test pin with neither key stays a plain
    completion. A reasoning pin also sends ``max_tokens`` so the scratchpad
    and the JSON action both fit in one reply.

    Example::

        persona_request_body({"model": "local-test"}, [])
        {"model": "local-test", "messages": [], "temperature": 0.2}
    """
    pin = pin or {}
    body = {
        "model": str(pin.get("model") or ""),
        "messages": messages,
        "temperature": 0.2,
    }
    reasoning = pin.get("reasoning")
    if reasoning:
        body["reasoning"] = reasoning
        body["max_tokens"] = int(pin.get("max_tokens") or _CATALOG_MAX_TOKENS)
    provider = pin.get("provider")
    if isinstance(provider, dict) and provider:
        body["provider"] = provider
    return body


def contemplate_pin(pin):
    """Return a persona pin that thinks on the catalog route when it named that model.

    Scenario files drawn before this field existed name
    ``deepseek/deepseek-v4.1-flash-1017`` and omit ``reasoning``. A persona
    call still asks for a medium scratchpad on DeepInfra FP8 with fallbacks
    off. A different model is returned unchanged. A pin that already sets
    ``reasoning``, including a false value, keeps that value.
    """
    merged = dict(pin or {})
    model = str(merged.get("model") or "")
    if model != CATALOG_PERSONA_MODEL:
        return merged
    if "reasoning" not in merged:
        merged["reasoning"] = dict(_CATALOG_REASONING)
        merged.setdefault("max_tokens", _CATALOG_MAX_TOKENS)
    if "provider" not in merged:
        merged["provider"] = dict(_CATALOG_PROVIDER)
    return merged


def complete_chat(base_url, model, messages, api_key="", timeout=120, pin=None):
    """Call an OpenAI-compatible ``/chat/completions`` endpoint.

    Returns ``{"content", "reasoning"}``. ``content`` is the assistant text.
    ``reasoning`` joins ``reasoning``, ``reasoning_content``, and any text in
    ``reasoning_details``, keeping each distinct string once. An empty
    scratchpad is an empty string. The provider sent nothing to store.

    ``base_url`` is the server root, such as ``https://openrouter.ai/api/v1``.
    A localhost URL is rewritten when this process is inside Docker. The call
    uses the standard library so the playtest package adds no dependency.
    ``pin`` supplies ``reasoning`` and ``provider`` for ``persona_request_body``.
    """
    url = rewrite_loopback(base_url).rstrip("/") + "/chat/completions"
    payload_pin = dict(pin or {})
    payload_pin["model"] = model
    payload = persona_request_body(payload_pin, messages)
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer %s" % api_key
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise PlaytestError("Model call failed: %s" % exc) from exc
    choices = body.get("choices") or []
    if not choices:
        raise PlaytestError("Model call returned no choices.")
    message = choices[0].get("message") or {}
    return {
        "content": str(message.get("content") or ""),
        "reasoning": _reasoning_text(message),
    }


def make_complete_fn(pin):
    """Return a ``complete(messages)`` callable for a model pin, or None.

    A pin is ``{"base_url", "model"}`` plus either ``api_key`` or
    ``api_key_env``. The environment name is how OpenRouter stays out of the
    scenario file. A missing pin means this voice is not configured. Callers
    then use the deterministic debrief drafter, or refuse a persona run,
    depending on the policy.

    The callable returns ``{"content", "reasoning"}``. A persona policy also
    accepts a plain string, which is what the unit tests hand back.
    """
    if not pin:
        return None
    base_url = str(pin.get("base_url") or "").strip()
    model = str(pin.get("model") or "").strip()
    if not base_url or not model:
        return None
    api_key = pin_api_key(pin)

    def complete(messages):
        """Send ``messages`` to the pinned model and return content plus reasoning."""
        return complete_chat(base_url, model, messages, api_key=api_key, pin=pin)

    return complete


def pin_api_key(pin):
    """Return the key for a model pin, from the pin or from the named environment variable.

    A direct ``api_key`` wins. Otherwise ``api_key_env`` is read from the
    process environment. The value is not written back onto the pin. An
    empty string means the call will go out without a bearer token.
    """
    direct = str((pin or {}).get("api_key") or "")
    if direct:
        return direct
    env_name = str((pin or {}).get("api_key_env") or "")
    if not env_name:
        return ""
    value = os.environ.get(env_name) or ""
    if value:
        return value
    # A keyless world hides OPENROUTER_API_KEY from the product. The persona
    # still reads the same secret from the playtest name.
    if env_name == "OPENROUTER_API_KEY":
        return os.environ.get("HOTFIX_PLAYTEST_PERSONA_KEY") or ""
    return ""


def make_policy(scenario, complete_fn=None):
    """Build the person for ``scenario``.

    ``complete_fn`` overrides the persona pin. Tests pass a list-backed
    function. A persona or hybrid scenario with neither a function nor a pin
    raises ``PlaytestError`` so a batch does not silently skip the person.
    """
    person = scenario.get("person") or {}
    kind = str(person.get("policy") or "script")
    if kind == "script":
        return ScriptPolicy(person.get("steps") or [])
    persona = _persona_from(person, complete_fn)
    if kind == "persona":
        return persona
    if kind == "hybrid":
        return HybridPolicy(person.get("prefix") or person.get("steps") or [], persona)
    raise PlaytestError("Unknown person policy %r." % kind)


def _persona_from(person, complete_fn):
    """Construct a ``PersonaPolicy``, requiring a model when none was injected."""
    complete = complete_fn or make_complete_fn(contemplate_pin(person.get("model") or {}))
    if complete is None:
        raise PlaytestError(
            "This scenario needs a persona model pin (person.model.base_url and person.model.model)."
        )
    brief = str(person.get("brief") or "")
    return PersonaPolicy(
        complete,
        brief=brief,
        max_turns=int(person.get("max_turns") or 40),
        max_seconds=float(person.get("max_seconds") or 600),
    )


class ScriptPolicy:
    """Replay a list of steps.

    A step with ``when`` is skipped when the current surface does not match,
    so a script can say "if a question is open, click the choice whose label
    contains this". Skipping happens inside one ``next`` call. The driver
    sees a single action. ``None`` means the script is finished.
    """

    def __init__(self, steps):
        self.steps = list(steps)
        self.index = 0

    def next(self, observation):
        """Return the next action dict, or None when the steps are used up."""
        while self.index < len(self.steps):
            step = dict(self.steps[self.index])
            self.index += 1
            expected = step.get("when")
            if expected and not _surface_matches(expected, observation):
                continue
            return _normalize_step(step)
        return None

    def remaining_budget(self):
        """A script has no turn or time budget."""
        return None


class PersonaPolicy:
    """Ask the persona model for one action at a time.

    Product actions (say, type, click, press) count toward ``max_turns``.
    Notes do not, but they are capped so a persona cannot note forever.
    The first unparseable reply gets one repair request. The second ends
    the session as ``invalid_action``, which the debrief then describes.
    """

    def __init__(self, complete_fn, brief, max_turns=12, max_seconds=600):
        self.complete_fn = complete_fn
        self.brief = brief
        self.max_turns = int(max_turns)
        self.max_seconds = float(max_seconds)
        self.product_turns = 0
        self.notes = 0
        self.started = time.monotonic()
        self.traces = []

    def remaining_budget(self):
        """Return turns and seconds still available before the next action."""
        turns_left = self.max_turns - self.product_turns
        if turns_left < 0:
            turns_left = 0
        seconds_left = self.max_seconds - (time.monotonic() - self.started)
        if seconds_left < 0:
            seconds_left = 0
        return {"turns": turns_left, "seconds": round(seconds_left, 1)}

    def next(self, observation):
        """Return one action. Budgets stop the session with ``budget_exhausted``."""
        if self.product_turns >= self.max_turns or self.notes >= self.max_turns:
            return {
                "action": "stop",
                "reason": "budget_exhausted",
                "why": "The turn budget was used up.",
            }
        if time.monotonic() - self.started >= self.max_seconds:
            return {
                "action": "stop",
                "reason": "budget_exhausted",
                "why": "The wall-clock budget was used up.",
            }
        messages = [
            {"role": "system", "content": PERSONA_SYSTEM},
            {"role": "user", "content": _persona_user(self.brief, observation)},
        ]
        raw = self.complete_fn(messages)
        content, reasoning = _reply_parts(raw)
        try:
            action = _parse_action(content)
        except ValueError as exc:
            self._remember(observation, content, reasoning, None, repair=False)
            messages.append({"role": "assistant", "content": content})
            messages.append({
                "role": "user",
                "content": "That was not one JSON action (%s). Reply with one JSON object." % exc,
            })
            raw = self.complete_fn(messages)
            content, reasoning = _reply_parts(raw)
            try:
                action = _parse_action(content)
            except ValueError:
                self._remember(observation, content, reasoning, None, repair=True)
                return {
                    "action": "stop",
                    "reason": "invalid_action",
                    "why": "The persona did not return an action.",
                    "impression": "",
                }
        self._remember(observation, content, reasoning, action, repair=len(messages) > 2)
        # A wait is the person watching. It spends time, not an action.
        if action["action"] in ("say", "type", "send", "click", "press", "scroll", "hover", "paste_key"):
            self.product_turns += 1
        elif action["action"] == "note":
            self.notes += 1
        return action

    def _remember(self, observation, content, reasoning, action, repair):
        """Append one model call to ``traces``.

        The observation is the screen that produced the decision. ``action``
        is None when the reply was not an action. Secrets are redacted here
        so the cache file never holds a token. The reasoning string is capped
        so one monologue cannot fill the record.
        """
        parsed = action or {}
        self.traces.append({
            "repair": bool(repair),
            "observation": _observation_record(observation),
            "content": _redact_secret(content),
            "reasoning": _clip_trace(_redact_secret(reasoning)),
            "action": str(parsed.get("action") or ""),
            "why": str(parsed.get("why") or ""),
            "impression": str(parsed.get("impression") or ""),
        })

    def interview(self, observation):
        """Ask the four exit questions and return the answers.

        The questions are fixed. The answers are the person's own words.
        A reply that is not JSON is kept as one note rather than discarded.
        """
        prompt = (
            "The session is over. Answer these four questions in JSON with keys "
            "got_it, hesitated, expected, better. Use your own words as the person. Do not grade.\n"
            "1. Did you, the person, get what you came for?\n"
            "2. Where did you, the person, hesitate?\n"
            "3. What did you, the person, expect instead?\n"
            "4. What would have been a better way for you, the person?\n\n"
            + _persona_user(self.brief, observation)
        )
        raw = self.complete_fn([
            {"role": "system", "content": "You were the person using the Hotfix Coder app. You were not the agent, and the agent's replies are not your words. Answer about your own experience as the user."},
            {"role": "user", "content": prompt},
        ])
        content, reasoning = _reply_parts(raw)
        answers = {"got_it": "", "hesitated": "", "expected": "", "better": ""}
        start = content.find("{")
        end = content.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(content[start:end + 1])
            except ValueError:
                data = {}
            if isinstance(data, dict):
                for key in answers:
                    answers[key] = str(data.get(key) or "")
        if not any(answers.values()):
            answers["got_it"] = content.strip()
        self.traces.append({
            "repair": False,
            "observation": _observation_record(observation),
            "content": _redact_secret(content),
            "reasoning": _clip_trace(_redact_secret(reasoning)),
            "action": "interview",
            "why": "",
            "impression": "",
        })
        return answers


class HybridPolicy:
    """Run a scripted prefix, then hand the session to the persona.

    The prefix is how a session gets through setup clicks before an open
    goal. A ``stop`` inside the prefix ends the session. The prefix does
    not hand off by stopping. It hands off by running out of steps.
    """

    def __init__(self, steps, persona):
        self.script = ScriptPolicy(steps)
        self.persona = persona
        self.script_done = False

    def remaining_budget(self):
        """The open goal is the persona's budget, including during the prefix."""
        return self.persona.remaining_budget()

    def next(self, observation):
        """Return the prefix action, then the persona's action."""
        if not self.script_done:
            action = self.script.next(observation)
            if action is not None:
                return action
            self.script_done = True
        return self.persona.next(observation)

    def interview(self, observation):
        """The interview belongs to the persona, after the prefix is done."""
        return self.persona.interview(observation)


def _surface_matches(expected, observation):
    """Return True when ``expected`` is the surface name now on screen."""
    return str(expected) == str((observation or {}).get("surface") or "")


def _normalize_step(step):
    """Copy a script step into the action dict the driver applies."""
    action = str(step.get("action") or "say")
    result = {"action": action, "why": str(step.get("why") or "")}
    if action == "say" or action == "type" or action == "note":
        result["text"] = str(step.get("text") or "")
    elif action == "send":
        result["text"] = ""
    elif action == "scroll":
        result["direction"] = str(step.get("direction") or "down")
    elif action == "press":
        result["key"] = str(step.get("key") or "")
    elif action == "click" or action == "hover":
        result["target"] = str(step.get("target") or "")
        result["match"] = str(step.get("match") or "")
        result["cell"] = str(step.get("cell") or "")
    elif action == "wait" or action == "paste_key":
        result["text"] = ""
    elif action == "stop":
        result["reason"] = str(step.get("reason") or "goal_met")
    if step.get("during"):
        result["during"] = True
    return result


def _persona_user(brief, observation):
    """Build the user message: the brief, then the current observation.

    ``viewport`` is the painted screen. ``composer_text`` is the unsent
    draft. The engine event list is not included.
    """
    payload = {
        "brief": brief,
        "surface": observation.get("surface"),
        "viewport": observation.get("viewport") or "",
        "composer_text": observation.get("composer_text") or "",
        "affordances": observation.get("affordances") or [],
        "transcript_tail": observation.get("transcript_tail") or [],
        "elapsed_s": observation.get("elapsed_s"),
        "turn_index": observation.get("turn_index"),
        "budget_remaining": observation.get("budget_remaining"),
        "running": observation.get("running"),
        "reply_streaming": observation.get("reply_streaming"),
        "screen_note": observation.get("screen_note") or "",
        "recent_actions": observation.get("recent_actions") or [],
        "repeat_warning": observation.get("repeat_warning") or "",
    }
    if observation.get("your_actions") is not None:
        payload["your_actions"] = observation.get("your_actions") or []
    if observation.get("workspace_digest"):
        payload["workspace_digest"] = observation["workspace_digest"]
    return json.dumps(payload, indent=2, sort_keys=True)


def _parse_action(raw):
    """Pull one action object out of a model reply.

    Models sometimes wrap JSON in prose. The first ``{`` through the last
    ``}`` is parsed. Anything that is not one of the known actions is refused.
    ``say`` stays accepted so an old reply replaces the box and sends,
    instead of being rejected mid-session.
    """
    text = str(raw or "")
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object")
    try:
        data = json.loads(text[start:end + 1])
    except ValueError as exc:
        raise ValueError("invalid JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("not an object")
    action = str(data.get("action") or "")
    if action not in ("say", "type", "send", "click", "hover", "press", "scroll", "wait", "note", "stop", "paste_key"):
        raise ValueError("unknown action %r" % action)
    data["action"] = action
    data["why"] = str(data.get("why") or "")
    # A missing impression is still a valid action. The fact sheet quotes
    # only the ones the model actually wrote.
    data["impression"] = str(data.get("impression") or "")
    return data


def take_persona_traces(policy):
    """Return the traces recorded since the last take, and clear that list.

    A hybrid policy keeps the traces on its inner persona. A script has none.
    The driver calls this after every ``next`` so a stop still keeps the
    call that decided to stop.
    """
    persona = getattr(policy, "persona", policy)
    traces = getattr(persona, "traces", None)
    if not traces:
        return []
    fresh = list(traces)
    del traces[:]
    return fresh


def _reply_parts(raw):
    """Split a model reply into ``(content, reasoning)``.

    A string reply is the content, with an empty scratchpad. That is what
    the canned tests return. A dict reply is what ``complete_chat`` returns.
    """
    if isinstance(raw, dict):
        return str(raw.get("content") or ""), str(raw.get("reasoning") or "")
    return str(raw or ""), ""


def _reasoning_text(message):
    """Join the scratchpad fields on one chat message.

    OpenRouter may send ``reasoning``, DeepSeek may send ``reasoning_content``,
    and either may send ``reasoning_details`` as a list of text parts. The
    same string is kept once, in the order the fields appear.
    """
    message = message or {}
    parts = []

    def add(text):
        cleaned = str(text or "").strip()
        if cleaned and cleaned not in parts:
            parts.append(cleaned)

    add(message.get("reasoning"))
    add(message.get("reasoning_content"))
    details = message.get("reasoning_details") or []
    if isinstance(details, list):
        for item in details:
            if isinstance(item, dict):
                add(item.get("text") or item.get("summary") or "")
            else:
                add(item)
    return "\n\n".join(parts)


def _observation_record(observation):
    """Copy the fields the persona was shown, and nothing the prompt omits.

    The engine event list is not in this record. The viewport is the
    screen that produced the decision, which is earlier than the viewport
    stored on the action after the hands move.
    """
    observation = observation or {}
    return {
        "surface": observation.get("surface"),
        "viewport": observation.get("viewport") or "",
        "composer_text": observation.get("composer_text") or "",
        "affordances": observation.get("affordances") or [],
        "transcript_tail": observation.get("transcript_tail") or [],
        "elapsed_s": observation.get("elapsed_s"),
        "turn_index": observation.get("turn_index"),
        "budget_remaining": observation.get("budget_remaining"),
        "running": observation.get("running"),
        "reply_streaming": observation.get("reply_streaming"),
        "recent_actions": observation.get("recent_actions") or [],
        "repeat_warning": observation.get("repeat_warning") or "",
        "your_actions": observation.get("your_actions") or [],
    }


def _redact_secret(text):
    """Replace an ``sk-`` token so a scratchpad cannot carry a key into the cache."""
    return _SECRET.sub("[redacted]", str(text or ""))


def _clip_trace(text):
    """Cap one scratchpad so a long monologue stays one row."""
    body = str(text or "")
    if len(body) <= _REASONING_CAP:
        return body
    return body[:_REASONING_CAP - 3] + "..."
