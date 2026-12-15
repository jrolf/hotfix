"""Check and synchronize Neo V7 JSON locale catalogs against source keys.

Scans ``hotfix_coder.neo_v7`` for ``t(...)``, ``mark(...)``, and ``localized(...)``
string keys and reports missing or orphaned entries across the six non-English
locale files. Pass ``--write`` to add missing keys (with empty string values)
and drop orphaned keys.
"""

import argparse
import importlib.util
import json
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
CODER_SRC = REPO_ROOT / "packages" / "hotfix-coder" / "src"
LOCALE_DIR = CODER_SRC / "hotfix_coder" / "neo_v7" / "locale"


def _load_i18n():
    """Load ``neo_v7/i18n.py`` directly so ``sync_locales.py`` needs only stdlib."""
    i18n_path = CODER_SRC / "hotfix_coder" / "neo_v7" / "i18n.py"
    spec = importlib.util.spec_from_file_location("neo_v7_i18n", i18n_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_i18n = _load_i18n()
DEFAULT_LANGUAGE = _i18n.DEFAULT_LANGUAGE
catalog_keys = _i18n.catalog_keys
language_ids = _i18n.language_ids


def _load_locale(path):
    """Read a JSON locale file into a dict, returning an empty dict if missing."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object in %s" % path)
    return data


def sync_locales(write=False):
    """Compare all non-English locale files against ``catalog_keys()`` and return a report."""
    keys = catalog_keys()
    key_set = set(keys)
    report = {}
    for lang_id in language_ids():
        if lang_id == DEFAULT_LANGUAGE:
            continue
        path = LOCALE_DIR / ("%s.json" % lang_id)
        existing = _load_locale(path)
        missing = [k for k in keys if not str(existing.get(k) or "")]
        orphaned = sorted(k for k in existing if k not in key_set)
        report[lang_id] = {
            "missing": missing,
            "orphaned": orphaned,
            "total_keys": len(keys),
        }
        if write:
            updated = {k: str(existing.get(k) or "") for k in keys}
            path.write_text(
                json.dumps(updated, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
    return report


def main(argv=None):
    """Run the locale catalog check or sync."""
    parser = argparse.ArgumentParser(description="Check or sync Neo V7 locale JSON catalogs.")
    parser.add_argument("--write", action="store_true", help="Add missing keys and remove orphaned keys.")
    args = parser.parse_args(argv)
    report = sync_locales(write=args.write)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
