"""Tests for Neo V7 internationalization, catalog integrity, and language switching."""

import asyncio
import json
from pathlib import Path
import re

from hotfix_coder.neo_v7 import i18n
from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.tokens import MODE_HINT_SOURCES
from hotfix_harness.conversation.modes import LANGUAGE_NAMES, public_mode_catalog
from tests.test_neo_v7 import FakeEngine


def test_normalize_language_valid_aliases_and_junk():
    """Normalize accepts canonical ids, regional aliases, case/underscore variants, and rejects junk."""
    assert i18n.normalize_language("en") == "en"
    assert i18n.normalize_language("ES-419") == "es-419"
    assert i18n.normalize_language("es") == "es-419"
    assert i18n.normalize_language("es_MX") == "es-419"
    assert i18n.normalize_language("es-la") == "es-419"
    assert i18n.normalize_language("pt") == "pt-BR"
    assert i18n.normalize_language("pt_br") == "pt-BR"
    assert i18n.normalize_language("FR") == "fr"
    assert i18n.normalize_language("de") == "de"
    assert i18n.normalize_language("JA") == "ja"
    assert i18n.normalize_language("zh") == "zh-Hans"
    assert i18n.normalize_language("zh_CN") == "zh-Hans"
    assert i18n.normalize_language("zh-hans") == "zh-Hans"
    assert i18n.normalize_language("") is None
    assert i18n.normalize_language("klingon") is None
    assert i18n.normalize_language(None) is None
    assert i18n.normalize_language(42) is None


def test_detect_system_language_precedence_and_defaults():
    """System detection prefers LC_ALL over LANG and falls back to English for C/POSIX/empty."""
    assert i18n.detect_system_language({"LANG": "pt_BR.UTF-8"}) == "pt-BR"
    assert i18n.detect_system_language({"LANG": "C"}) == "en"
    assert i18n.detect_system_language({"LANG": "POSIX"}) == "en"
    assert i18n.detect_system_language({}) == "en"
    assert i18n.detect_system_language({"LC_ALL": "ja_JP.UTF-8", "LANG": "fr_FR.UTF-8"}) == "ja"
    assert i18n.detect_system_language({"LC_MESSAGES": "zh_CN.UTF-8", "LANG": "de_DE.UTF-8"}) == "zh-Hans"


def test_t_english_fallback_and_broken_placeholder(monkeypatch):
    """t() returns the English key when unmapped and survives broken placeholders in a catalog."""
    i18n.set_language("en")
    assert i18n.current_language() == "en"
    assert i18n.t("View Logs") == "View Logs"
    assert i18n.t("Session: %(amount)s", amount="$0.12") == "Session: $0.12"

    monkeypatch.setattr(
        i18n,
        "_ACTIVE_CATALOG",
        {
            "View Logs": "Logs anzeigen",
            "Empty value": "",
            "Session: %(amount)s": "Sitzung: %(wrong_key)s",
        },
    )
    assert i18n.t("View Logs") == "Logs anzeigen"
    assert i18n.t("Not in catalog") == "Not in catalog"
    assert i18n.t("Empty value") == "Empty value"
    assert i18n.t("Session: %(amount)s", amount="$0.12") == "Session: $0.12"


def test_ctrl_o_cycles_languages_persists_and_notifies_engine():
    """Pressing Ctrl+O cycles through all seven languages, persists each, and notifies the engine."""
    saved = []
    engine = FakeEngine()
    app = NeoV7App(engine=engine, skip_onboarding=True, save_settings=lambda u: saved.append(dict(u)))

    async def _run():
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause(0.1)
            await pilot.press("ctrl+o")
            await pilot.pause(0.05)
            assert i18n.current_language() == "es-419"
            assert saved[-1] == {"language": "es-419"}
            assert engine.languages[-1] == "es-419"

            for _ in range(6):
                await pilot.press("ctrl+o")
                await pilot.pause(0.02)
            assert i18n.current_language() == "en"
            assert saved[-1] == {"language": "en"}
            assert engine.languages[-1] == "en"

    asyncio.run(_run())


def test_app_loads_saved_language_and_ignores_junk():
    """Saved language is activated at startup and declared on mount; unknown values fall back to en."""
    engine_de = FakeEngine()
    engine_de.session.config["language"] = "de"
    app_de = NeoV7App(engine=engine_de, skip_onboarding=True)
    assert i18n.current_language() == "de"

    async def _run_de():
        async with app_de.run_test(size=(120, 36)) as pilot:
            await pilot.pause(0.05)
            assert engine_de.languages == ["de"]

    asyncio.run(_run_de())

    engine_bad = FakeEngine()
    engine_bad.session.config["language"] = "klingon"
    NeoV7App(engine=engine_bad, skip_onboarding=True)
    assert i18n.current_language() == "en"


_PLACEHOLDER_RE = re.compile(r"%\(([^)]+)\)[sd]")


def test_locale_catalogs_complete_and_valid():
    """Every non-English catalog has all extracted keys, no orphans, and matching placeholders."""
    keys = i18n.catalog_keys()
    key_set = set(keys)
    locale_dir = Path(i18n.__file__).parent / "locale"
    for lang_id in i18n.language_ids():
        if lang_id == i18n.DEFAULT_LANGUAGE:
            continue
        path = locale_dir / ("%s.json" % lang_id)
        assert path.exists(), "Missing locale file: %s" % path
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        for key, value in data.items():
            assert isinstance(key, str) and isinstance(value, str)
            assert value.strip(), "Empty translation for %r in %s" % (key, lang_id)
        missing = sorted(key_set - set(data.keys()))
        orphaned = sorted(set(data.keys()) - key_set)
        assert not missing, "Missing keys in %s: %s" % (lang_id, missing[:5])
        assert not orphaned, "Orphaned keys in %s: %s" % (lang_id, orphaned[:5])
        for key in keys:
            expected_ph = set(_PLACEHOLDER_RE.findall(key))
            actual_ph = set(_PLACEHOLDER_RE.findall(data[key]))
            assert actual_ph == expected_ph, "Placeholder mismatch for %r in %s" % (key, lang_id)


def test_mode_hint_sources_cover_public_mode_catalog():
    """Every summary in ``public_mode_catalog()`` is tracked in ``MODE_HINT_SOURCES``."""
    catalog = public_mode_catalog()
    assert len(MODE_HINT_SOURCES) == len(catalog)
    for spec in catalog:
        assert MODE_HINT_SOURCES[spec["id"]] == spec["summary"]


def test_coder_and_harness_language_sets_match():
    """Coder ``language_ids()`` and harness ``LANGUAGE_NAMES`` stay in exact sync."""
    assert set(i18n.language_ids()) == set(LANGUAGE_NAMES.keys())


def test_sheet_translations_match_verbatim():
    """Sample high-visibility entries in every catalog match the binding translation sheet."""
    samples = {
        "Settings": {
            "es-419": "Configuraci\u00f3n",
            "pt-BR": "Configura\u00e7\u00f5es",
            "fr": "Param\u00e8tres",
            "de": "Einstellungen",
            "ja": "\u8a2d\u5b9a",
            "zh-Hans": "\u8bbe\u7f6e",
        },
        "Choose your language": {
            "es-419": "Elige tu idioma",
            "pt-BR": "Escolha seu idioma",
            "fr": "Choisissez votre langue",
            "de": "W\u00e4hle deine Sprache",
            "ja": "\u8a00\u8a9e\u3092\u9078\u629e\u3057\u3066\u304f\u3060\u3055\u3044",
            "zh-Hans": "\u9009\u62e9\u8bed\u8a00",
        },
        "Shortcuts": {
            "es-419": "Atajos",
            "pt-BR": "Atalhos",
            "fr": "Raccourcis",
            "de": "Tastenk\u00fcrzel",
            "ja": "\u30b7\u30e7\u30fc\u30c8\u30ab\u30c3\u30c8",
            "zh-Hans": "\u5feb\u6377\u952e",
        },
        "View Logs": {
            "es-419": "Ver registros",
            "pt-BR": "Ver logs",
            "fr": "Journaux",
            "de": "Logs anzeigen",
            "ja": "\u30ed\u30b0\u3092\u8868\u793a",
            "zh-Hans": "\u67e5\u770b\u65e5\u5fd7",
        },
        "Collaborate and execute.": {
            "es-419": "Colaborar y ejecutar.",
            "pt-BR": "Colaborar e executar.",
            "fr": "Collaborer et ex\u00e9cuter.",
            "de": "Zusammenarbeiten und umsetzen.",
            "ja": "\u5354\u529b\u3057\u3066\u5b9f\u884c\u3059\u308b\u3002",
            "zh-Hans": "\u534f\u4f5c\u5e76\u6267\u884c\u3002",
        },
        "Session: %(amount)s": {
            "es-419": "Sesi\u00f3n: %(amount)s",
            "pt-BR": "Sess\u00e3o: %(amount)s",
            "fr": "Session : %(amount)s",
            "de": "Sitzung: %(amount)s",
            "ja": "\u30bb\u30c3\u30b7\u30e7\u30f3: %(amount)s",
            "zh-Hans": "\u4f1a\u8bdd: %(amount)s",
        },
        "Jump to latest": {
            "es-419": "Ir al final",
            "pt-BR": "Ir ao final",
            "fr": "Aller \u00e0 la fin",
            "de": "Zum Ende",
            "ja": "\u6700\u65b0\u3078\u79fb\u52d5",
            "zh-Hans": "\u8df3\u5230\u6700\u65b0",
        },
        "Open Workspace": {
            "es-419": "Empezar",
            "pt-BR": "Come\u00e7ar",
            "fr": "Commencer",
            "de": "Loslegen",
            "ja": "\u59cb\u3081\u308b",
            "zh-Hans": "\u5f00\u59cb",
        },
        "No edits yet": {
            "es-419": "Sin cambios",
            "pt-BR": "Sem altera\u00e7\u00f5es",
            "fr": "Aucune modification",
            "de": "Keine \u00c4nderungen",
            "ja": "\u5909\u66f4\u306a\u3057",
            "zh-Hans": "\u6682\u65e0\u66f4\u6539",
        },
        "Send": {
            "es-419": "Enviar",
            "pt-BR": "Enviar",
            "fr": "Envoyer",
            "de": "Senden",
            "ja": "\u9001\u4fe1",
            "zh-Hans": "\u53d1\u9001",
        },
        "Close": {
            "es-419": "Cerrar",
            "pt-BR": "Fechar",
            "fr": "Fermer",
            "de": "Schlie\u00dfen",
            "ja": "\u9589\u3058\u308b",
            "zh-Hans": "\u5173\u95ed",
        },
    }
    locale_dir = Path(i18n.__file__).parent / "locale"
    for lang_id in i18n.language_ids():
        if lang_id == i18n.DEFAULT_LANGUAGE:
            continue
        data = json.loads((locale_dir / ("%s.json" % lang_id)).read_text(encoding="utf-8"))
        for key, per_lang in samples.items():
            assert data[key] == per_lang[lang_id]


def test_first_run_greeting_live_preview_persist_and_skip_on_restart():
    """First run opens the greeting step, live-previews on arrow, persists on confirm, and skips on restart."""
    from hotfix_coder.neo_v7.onboarding import OnboardingScreen

    async def _run():
        saved = []
        engine = FakeEngine()
        engine.session.config["language"] = None
        app = NeoV7App(
            engine=engine,
            settings={"motion": "off"},
            skip_onboarding=False,
            save_settings=saved.append,
        )
        # Stub readiness so only the language step is needed.
        app._needs_onboarding = lambda: False

        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, OnboardingScreen)
            assert app.screen._step == "language"
            assert app.screen._language_only is True
            assert app.screen._greeting_timer is None
            greeting_text = str(app.screen.query_one("#onb-greeting").render())
            assert "Hello" in greeting_text

            # Move down to es-419 and verify live preview without saving yet.
            await pilot.press("down")
            await pilot.pause()
            assert i18n.current_language() == "es-419"
            assert not saved

            # Confirm with Enter -> dismisses language-only modal and persists.
            await pilot.press("enter")
            await pilot.pause()
            assert not isinstance(app.screen, OnboardingScreen)
            assert {"language": "es-419"} in saved
            assert engine.languages[-1] == "es-419"

        # Restart with saved language -> greeting step does not open again.
        engine2 = FakeEngine()
        engine2.session.config["language"] = "es-419"
        saved2 = []
        app2 = NeoV7App(
            engine=engine2,
            settings={"motion": "off"},
            skip_onboarding=False,
            save_settings=saved2.append,
        )
        app2._needs_onboarding = lambda: False
        async with app2.run_test(size=(120, 36)) as pilot2:
            await pilot2.pause()
            assert not isinstance(app2.screen, OnboardingScreen)
            assert i18n.current_language() == "es-419"

    asyncio.run(_run())



