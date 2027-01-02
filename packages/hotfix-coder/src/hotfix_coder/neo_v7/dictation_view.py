"""What dictation says: state in, strings and rows out.

Every decision about words is here, in functions that touch no widget. The
setup screen and the mixin only draw the result. Strings go through ``t()``
or ``mark()`` so the locale catalogs can translate them.
"""

from hotfix_coder.neo_v7.i18n import mark, t
from hotfix_coder.neo_v7.tokens import GLYPHS


# Failure kinds from ``stt.classify_failure``, each with one sentence.
FAILURES = {
    "auth": mark("The dictation key was refused. Check the key and try again."),
    "credits": mark("The dictation account is out of credit."),
    "rate": mark("The dictation provider asked Hotfix to wait. Try again in a moment."),
    "format": mark("The dictation provider could not read the recording."),
    "network": mark("Dictation could not reach the provider."),
    "server": mark("The dictation provider had a server error."),
    "empty": mark("The dictation provider returned no text."),
}


def status_line(state, seconds, level, motion):
    """Return the one-row status text for listening or transcribing.

    ``state`` is ``listening`` or ``transcribing``. ``seconds`` is elapsed
    recording time. ``level`` is 0.0 to 1.0. ``motion`` is unused today and
    kept so the mixin can pass the live setting without a second call.
    """
    if state == "transcribing":
        return t("Transcribing...")
    meter = level_glyphs(level)
    elapsed = "%.1f" % float(seconds or 0.0)
    return (
        GLYPHS["rec"]
        + " "
        + t("Listening")
        + "  "
        + elapsed
        + "s  "
        + meter
        + "  "
        + t("Release to finish")
    )


def level_glyphs(level):
    """Return a short meter made of the spark glyphs, from quiet to loud."""
    spark = GLYPHS["spark"]
    level = float(level or 0.0)
    if level < 0.0:
        level = 0.0
    if level > 1.0:
        level = 1.0
    count = 6
    filled = int(round(level * count))
    chars = []
    for index in range(count):
        if index < filled:
            chars.append(spark[-1])
        else:
            chars.append(spark[0])
    return "".join(chars)


def insert_with_spacing(before, transcript):
    """Return the text to insert at the caret.

    A leading space is added when ``before`` is non-empty and does not already
    end in whitespace, so a dictated sentence does not glue onto the last word.
    """
    text = str(transcript or "").strip()
    if not text:
        return ""
    before = str(before or "")
    if before and not before[-1].isspace():
        return " " + text
    return text


def failure_sentence(kind):
    """Return one translated sentence for a transcribe failure kind."""
    key = FAILURES.get(str(kind or ""), FAILURES["server"])
    return t(key)


def provider_rows(catalog, has_key):
    """Return provider rows: ``{"id", "label", "note"}``.

    ``has_key`` is a callable that takes a secret name and returns True when a
    key is saved. OpenRouter is first.
    """
    rows = []
    for provider in (catalog or {}).get("providers") or []:
        secret = str(provider.get("secret") or "")
        saved = bool(has_key(secret)) if callable(has_key) else False
        status = t("key saved") if saved else t("no key")
        label = str(provider.get("name") or provider.get("id") or "")
        rows.append(
            {
                "id": str(provider.get("id") or ""),
                "label": label + "  " + status,
                "note": t(provider.get("note") or ""),
            }
        )
    return rows


def model_rows(provider):
    """Return model rows for one provider, best first: ``{"id", "label", "why"}``."""
    rows = []
    for model in (provider or {}).get("models") or []:
        rows.append(
            {
                "id": str(model.get("id") or ""),
                "label": str(model.get("name") or model.get("id") or ""),
                "why": t(model.get("why") or ""),
            }
        )
    return rows


def setup_steps(provider, has_key):
    """Return the setup step ids that apply for this provider and key state.

    The key step is skipped when a key is already saved. The model step is
    skipped when the provider has one model.
    """
    steps = ["provider"]
    if not has_key:
        steps.append("key")
    models = (provider or {}).get("models") or []
    if len(models) != 1:
        steps.append("model")
    steps.append("check")
    steps.append("try")
    return steps


def settings_rows(config, mic, has_key):
    """Return the Settings key-value rows for the Dictation tab."""
    config = config or {}
    mic = mic or {}
    provider = str(config.get("provider") or "")
    model = str(config.get("model") or "")
    key_word = t("Set") if has_key else t("Missing")
    mic_name = str(mic.get("name") or "")
    if not mic.get("ok"):
        mic_name = t("Not found")
    return [
        (t("Provider"), provider or t("None")),
        (t("Model"), model or t("None")),
        (t("Key"), key_word),
        (t("Hold key"), t("Ctrl+Space or Cmd+Space")),
        (t("Microphone"), mic_name or t("Not found")),
    ]
