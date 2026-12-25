"""Lightweight internationalization helpers and catalog loader for Neo V7.

This module intentionally uses only the Python standard library so it can be
imported at startup, inside data tables in ``tokens.py``, and in unit tests
without pulling in Textual.
"""

import ast
import json
import os
from pathlib import Path


DEFAULT_LANGUAGE = "en"

LANGUAGES = [
    {"id": "en", "native": "English", "english": "English", "greeting": "Hello"},
    {"id": "es-419", "native": "Espa\u00f1ol", "english": "Latin American Spanish", "greeting": "Hola"},
    {"id": "pt-BR", "native": "Portugu\u00eas", "english": "Brazilian Portuguese", "greeting": "Ol\u00e1"},
    {"id": "fr", "native": "Fran\u00e7ais", "english": "French", "greeting": "Bonjour"},
    {"id": "de", "native": "Deutsch", "english": "German", "greeting": "Hallo"},
    {"id": "ja", "native": "\u65e5\u672c\u8a9e", "english": "Japanese", "greeting": "\u3053\u3093\u306b\u3061\u306f"},
    {"id": "zh-Hans", "native": "\u7b80\u4f53\u4e2d\u6587", "english": "Simplified Chinese", "greeting": "\u4f60\u597d"},
]

_ENTRY_BY_ID = {entry["id"]: entry for entry in LANGUAGES}

_CANONICAL_LOWER = {entry["id"].lower(): entry["id"] for entry in LANGUAGES}

_ALIASES = {
    "es": "es-419",
    "es-mx": "es-419",
    "es-la": "es-419",
    "pt": "pt-BR",
    "pt-br": "pt-BR",
    "zh": "zh-Hans",
    "zh-cn": "zh-Hans",
    "zh-hans": "zh-Hans",
}

_SYSTEM_PREFIX_MAP = {
    "es": "es-419",
    "pt": "pt-BR",
    "fr": "fr",
    "de": "de",
    "ja": "ja",
    "zh": "zh-Hans",
}

# One process renders one interface, so module-level active state lets
# data tables call ``mark`` at import time without threading an app object.
_ACTIVE_LANGUAGE = DEFAULT_LANGUAGE
_ACTIVE_CATALOG = {}


def language_ids():
    """Return the seven supported language identifiers in cycle order."""
    return [entry["id"] for entry in LANGUAGES]


def language_entry(lang_id):
    """Return a copy of the language metadata dict for ``lang_id``, or English when unknown."""
    canonical = normalize_language(lang_id) or DEFAULT_LANGUAGE
    return dict(_ENTRY_BY_ID[canonical])


def normalize_language(value):
    """Normalize ``value`` to a supported language id, or return None when unknown.

    Matching is case-insensitive and treats underscores as hyphens, accepting
    common regional aliases such as ``es``, ``es_MX``, ``pt``, and ``zh_CN``.
    Never raises on unexpected input.
    """
    if not isinstance(value, str):
        return None
    cleaned = value.strip().replace("_", "-").lower()
    if not cleaned:
        return None
    if cleaned in _CANONICAL_LOWER:
        return _CANONICAL_LOWER[cleaned]
    if cleaned in _ALIASES:
        return _ALIASES[cleaned]
    return None


def detect_system_language(env=None):
    """Infer a supported language id from ``LC_ALL``, ``LC_MESSAGES``, or ``LANG``.

    Returns ``"en"`` when none of those variables match one of the supported
    languages (including ``C`` and ``POSIX``).
    """
    source = os.environ if env is None else env
    raw = ""
    for var_name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        candidate = str(source.get(var_name) or "").strip()
        if candidate:
            raw = candidate
            break
    if not raw:
        return DEFAULT_LANGUAGE
    base = raw.split(".", 1)[0].split("@", 1)[0].strip().replace("_", "-")
    if not base or base.upper() in ("C", "POSIX"):
        return DEFAULT_LANGUAGE
    prefix = base.split("-", 1)[0].lower()
    return _SYSTEM_PREFIX_MAP.get(prefix, DEFAULT_LANGUAGE)


def _locale_dir():
    """Return the directory holding the JSON translation catalogs."""
    return Path(__file__).parent / "locale"


def _load_catalog(lang_id):
    """Load the JSON catalog for ``lang_id``, returning an empty dict on any error."""
    path = _locale_dir() / ("%s.json" % lang_id)
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def set_language(lang_id):
    """Activate ``lang_id`` (falling back to English when unknown) and return the active id."""
    global _ACTIVE_LANGUAGE, _ACTIVE_CATALOG
    canonical = normalize_language(lang_id) or DEFAULT_LANGUAGE
    _ACTIVE_LANGUAGE = canonical
    if canonical == DEFAULT_LANGUAGE:
        _ACTIVE_CATALOG = {}
    else:
        _ACTIVE_CATALOG = _load_catalog(canonical)
    return canonical


def current_language():
    """Return the currently active language id."""
    return _ACTIVE_LANGUAGE


def t(text, **values):
    """Translate ``text`` using the active catalog, with English fallback and safe formatting."""
    translated = _ACTIVE_CATALOG.get(text)
    if not translated:
        translated = text
    if not values:
        return translated
    try:
        return translated % values
    except Exception:
        return text % values


def mark(text):
    """Return ``text`` unchanged so ``catalog_keys`` can discover strings in data tables."""
    return text


def _apply_widget_text(widget, value):
    """Update ``widget`` visible text without importing Textual."""
    if hasattr(widget, "label"):
        widget.label = value
    elif hasattr(widget, "update"):
        widget.update(value)


def localized(widget, text, prefix="", suffix=""):
    """Tag ``widget`` with its English source and set its initial translated label."""
    widget.i18n_source = (prefix, text, suffix)
    _apply_widget_text(widget, prefix + t(text) + suffix)
    return widget


def relabel(root):
    """Re-apply translations to every ``localized`` widget under ``root``."""
    for widget in root.query("*"):
        source = getattr(widget, "i18n_source", None)
        if not isinstance(source, tuple) or len(source) != 3:
            continue
        prefix, text, suffix = source
        _apply_widget_text(widget, prefix + t(text) + suffix)


def _call_name(node):
    """Return the bare function name for a simple or attribute call AST node."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _string_literal(node):
    """Return the string value if ``node`` is a string literal, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def catalog_keys(package_dir=None):
    """Scan Python files under ``package_dir`` (default ``neo_v7``) for ``t``, ``mark``, and ``localized`` keys."""
    target_dir = Path(package_dir) if package_dir is not None else Path(__file__).parent
    keys = set()
    for py_path in sorted(target_dir.glob("*.py")):
        try:
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        except Exception:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node)
            if name in ("t", "mark") and node.args:
                lit = _string_literal(node.args[0])
                if lit is not None:
                    keys.add(lit)
            elif name == "localized" and len(node.args) >= 2:
                lit = _string_literal(node.args[1])
                if lit is not None:
                    keys.add(lit)
    return sorted(keys)
