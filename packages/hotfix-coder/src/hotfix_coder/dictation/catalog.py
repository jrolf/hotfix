"""Read the dictation catalog and turn saved settings into a working config.

The catalog is data: providers, ranked models, and the four audio numbers the
pause experiment can change without a code change. This module loads that file
once and answers the questions the interface and the speech client both ask.

``config_problem`` is the gate before a recording starts. An empty string means
dictation can run. Any other return is one sentence the person can act on.
"""

import json
import os


_CATALOG = None


def catalog_path():
    """Return the absolute path of ``catalog.json`` next to this module."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "catalog.json")


def load_catalog():
    """Return the dictation catalog as a plain dict.

    The file is read once per process. Later calls return the same object, so
    callers may treat the result as read-only.

    Example: ``load_catalog()["providers"][0]["id"]`` is ``"openrouter"``.
    """
    global _CATALOG
    if _CATALOG is None:
        with open(catalog_path(), "r", encoding="utf-8") as handle:
            _CATALOG = json.load(handle)
    return _CATALOG


def provider_entry(provider_id):
    """Return the catalog row for ``provider_id``, or ``None`` when it is unknown.

    Example: ``provider_entry("deepgram")["secret"]`` is ``"DEEPGRAM_API_KEY"``.
    """
    wanted = str(provider_id or "")
    for row in load_catalog().get("providers") or []:
        if row.get("id") == wanted:
            return row
    return None


def model_entry(provider_id, model_id):
    """Return the model row for ``provider_id`` and ``model_id``, or ``None``.

    A custom OpenRouter model id that is not in the ranked list is still a
    valid choice. This function only looks up listed rows. Callers that accept
    a typed id should treat a missing row as ``{"id": model_id, "upload": "flac",
    "keyterms": True}`` rather than as a failure.
    """
    provider = provider_entry(provider_id)
    if provider is None:
        return None
    wanted = str(model_id or "")
    for row in provider.get("models") or []:
        if row.get("id") == wanted:
            return row
    return None


def default_model(provider_id):
    """Return the first listed model id for ``provider_id``, or an empty string.

    The catalog lists models best first, so the first row is the default.
    """
    provider = provider_entry(provider_id)
    if provider is None:
        return ""
    models = provider.get("models") or []
    if not models:
        return ""
    return str(models[0].get("id") or "")


def dictation_config(settings):
    """Return ``{"enabled", "provider", "model", "language"}`` from saved settings.

    Missing keys take the off defaults. An empty model becomes the catalog
    default for the chosen provider, so a saved provider without a model still
    has a working row.

    Example: ``dictation_config({})`` returns enabled False and empty strings.
    """
    settings = settings or {}
    enabled = bool(settings.get("dictation_enabled"))
    provider = str(settings.get("dictation_provider") or "")
    model = str(settings.get("dictation_model") or "")
    language = str(settings.get("dictation_language") or "")
    if provider and not model:
        model = default_model(provider)
    return {
        "enabled": enabled,
        "provider": provider,
        "model": model,
        "language": language,
    }


def config_problem(config, get_secret):
    """Return an empty string when dictation can run, or one sentence naming the gap.

    ``get_secret`` is a callable that takes a secret name and returns the saved
    value or a falsey result. The interface passes ``hotfix_harness.sovereignty.secrets.get_secret``.
    Tests pass a small stub.

    The sentences are English source strings. The interface wraps them with
    ``t()`` when it shows them.
    """
    config = config or {}
    if not config.get("enabled"):
        return "Dictation is off."
    provider_id = str(config.get("provider") or "")
    if not provider_id:
        return "Choose a dictation provider."
    provider = provider_entry(provider_id)
    if provider is None:
        return "That dictation provider is not listed."
    model_id = str(config.get("model") or "")
    if not model_id:
        return "Choose a dictation model."
    listed = model_entry(provider_id, model_id)
    if listed is None and provider_id != "openrouter":
        return "That dictation model is not listed."
    secret_name = str(provider.get("secret") or "")
    key = ""
    if secret_name and get_secret is not None:
        key = get_secret(secret_name) or ""
    if not key:
        name = str(provider.get("name") or provider_id)
        article = "an" if name[:1].lower() in "aeiou" else "a"
        return "Save %s %s key to use dictation." % (article, name)
    return ""
