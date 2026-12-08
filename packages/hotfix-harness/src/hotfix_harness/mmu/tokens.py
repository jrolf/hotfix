"""Usage-calibrated zero-dependency token accounting for the 50k Context MMU.

Different open-weight and frontier tokenizers (Qwen3, GLM-5, Llama-3, Claude, GPT) average
between 3.1 and 4.3 characters per token on mixed code and JSON. Rather than pulling in compiled
tokenizer wheels, ``TokenCalibrator`` starts each model at ``3.5`` chars/token and updates an
exponential moving average after every ``LLM.chat()`` response using server-reported
``usage['prompt_tokens']``. Ratios are clamped to ``[2.2, 5.5]`` so pathological binary or
whitespace payloads cannot distort budget enforcement.
"""

import json
import math
import threading


DEFAULT_CHARS_PER_TOKEN = 3.5
MIN_CHARS_PER_TOKEN = 2.2
MAX_CHARS_PER_TOKEN = 5.5
EMA_ALPHA = 0.30
MESSAGE_OVERHEAD_TOKENS = 4


class TokenCalibrator:
    """Thread-safe per-model ``chars_per_token`` estimator calibrated from live usage."""

    def __init__(self, initial_ratio=DEFAULT_CHARS_PER_TOKEN):
        """Initialize the calibrator with a default character-to-token ratio."""
        self.default_ratio = float(initial_ratio)
        self._ratios = {}
        self._lock = threading.Lock()

    def ratio_for(self, model_id=None):
        """Return the active ``chars_per_token`` ratio for ``model_id``."""
        if not model_id:
            return self.default_ratio
        with self._lock:
            return self._ratios.get(str(model_id), self.default_ratio)

    def observe(self, model_id, prompt_chars, reported_prompt_tokens):
        """Update ``model_id``'s ratio from actual character count and server ``prompt_tokens``."""
        if not model_id:
            return self.default_ratio
        chars = int(prompt_chars or 0)
        tokens = int(reported_prompt_tokens or 0)
        if chars < 64 or tokens < 16:
            return self.ratio_for(model_id)

        measured = float(chars) / float(tokens)
        clamped = max(MIN_CHARS_PER_TOKEN, min(MAX_CHARS_PER_TOKEN, measured))
        key = str(model_id)
        with self._lock:
            previous = self._ratios.get(key, self.default_ratio)
            updated = (1.0 - EMA_ALPHA) * previous + EMA_ALPHA * clamped
            self._ratios[key] = updated
            return updated

    def estimate_text(self, text, model_id=None):
        """Estimate token count for a plain string."""
        if not text:
            return 0
        ratio = self.ratio_for(model_id)
        return max(1, int(math.ceil(len(str(text)) / ratio)))

    def estimate_message(self, message, model_id=None):
        """Estimate token count for one OpenAI-shaped message dict (including tool_calls)."""
        if not isinstance(message, dict):
            return self.estimate_text(str(message or ""), model_id=model_id)

        total_chars = 0
        content = message.get("content")
        if isinstance(content, str):
            total_chars += len(content)
        elif isinstance(content, list):
            total_chars += len(json.dumps(content, ensure_ascii=True))

        if message.get("reasoning"):
            total_chars += len(str(message["reasoning"]))
        if message.get("tool_calls"):
            total_chars += len(json.dumps(message["tool_calls"], sort_keys=True))
        if message.get("name"):
            total_chars += len(str(message["name"]))

        ratio = self.ratio_for(model_id)
        body_tokens = int(math.ceil(total_chars / ratio)) if total_chars > 0 else 0
        return MESSAGE_OVERHEAD_TOKENS + body_tokens

    def estimate_messages(self, messages, model_id=None):
        """Estimate total tokens across a sequence of messages."""
        total = 0
        for msg in messages or []:
            total += self.estimate_message(msg, model_id=model_id)
        return total

    def estimate_tools(self, tool_schemas, model_id=None):
        """Estimate tokens consumed by serialized OpenAI function-tool declarations."""
        if not tool_schemas:
            return 0
        serialized = json.dumps(tool_schemas, sort_keys=True)
        return self.estimate_text(serialized, model_id=model_id)


_GLOBAL_CALIBRATOR = TokenCalibrator()


def default_calibrator():
    """Return the shared process-wide ``TokenCalibrator`` instance."""
    return _GLOBAL_CALIBRATOR


def estimate_tokens(text, model_id=None, calibrator=None):
    """Convenience wrapper estimating tokens for ``text``."""
    active = calibrator or _GLOBAL_CALIBRATOR
    return active.estimate_text(text, model_id=model_id)


def estimate_message_tokens(message, model_id=None, calibrator=None):
    """Convenience wrapper estimating tokens for a single message dict."""
    active = calibrator or _GLOBAL_CALIBRATOR
    return active.estimate_message(message, model_id=model_id)
