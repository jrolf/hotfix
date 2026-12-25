"""Secrets lookup chain (mode-600 file -> env -> workspace .env -> macOS Keychain) and subprocess env scrubber."""

import json
import os
import stat
import subprocess
import sys
import tempfile

from hotfix_harness.config import hotfix_home
from hotfix_harness.sovereignty.redact import is_secret_env_name, register_env_secrets, register_secret_value


KEYCHAIN_SERVICES = ("hotfix", "tf-coder-v2")

# Environment variables that every shell already defines. They are not secrets, and
# resolving them has two concrete harms: an imported MCP config that references
# ``${env:HOME}`` would embed the home path in a server spec, and the resolved path
# would be registered in REDACTIONS so every transcript printed "[redacted: HOME]".
# Refusing them keeps the redaction list to actual credentials.
ORDINARY_OS_VARIABLES = frozenset({
    "HOME",
    "USER",
    "LOGNAME",
    "PATH",
    "SHELL",
    "PWD",
    "OLDPWD",
    "TMPDIR",
    "TEMP",
    "TMP",
    "TERM",
    "TERM_PROGRAM",
    "LANG",
    "LANGUAGE",
    "LC_ALL",
    "LC_CTYPE",
    "PYTHONPATH",
    "PYTHONHOME",
    "VIRTUAL_ENV",
    "NVM_DIR",
    "NVM_BIN",
    "HOSTNAME",
    "EDITOR",
    "VISUAL",
    "PAGER",
    "DISPLAY",
    "SHLVL",
    "_",
})


# Secret names that answer for another name when the primary is unset. Google documents
# both GEMINI_API_KEY and GOOGLE_API_KEY for the Gemini API, and people have either one.
SECRET_ALIASES = {
    "GEMINI_API_KEY": ("GOOGLE_API_KEY",),
}


def is_ordinary_os_variable(name):
    """Return True when ``name`` is a shell variable that is never a secret."""
    return str(name or "").strip().upper() in ORDINARY_OS_VARIABLES


def _secrets_file_path(home_dir=None):
    """Return ``<HOTFIX_HOME>/secrets.json``."""
    return os.path.join(home_dir or hotfix_home(), "secrets.json")


def _read_mode600_secrets(home_dir=None):
    """Read ``<HOTFIX_HOME>/secrets.json``, enforcing mode ``0600`` when present on POSIX."""
    path = _secrets_file_path(home_dir)
    if not os.path.exists(path):
        return {}
    try:
        current_mode = stat.S_IMODE(os.stat(path).st_mode)
        if current_mode & 0o077:
            os.chmod(path, 0o600)
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_mode600_secrets(data, home_dir=None):
    """Write ``data`` atomically to ``<HOTFIX_HOME>/secrets.json`` with strict ``0600`` permissions."""
    path = _secrets_file_path(home_dir)
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_sec_", dir=folder)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _keychain_get(name):
    """Query macOS Keychain for ``name`` (``hotfix`` service first, legacy fallback)."""
    if sys.platform != "darwin":
        return ""
    for service in KEYCHAIN_SERVICES:
        try:
            completed = subprocess.run(
                ["security", "find-generic-password", "-s", service, "-a", str(name), "-w"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if completed.returncode == 0:
                return completed.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
    return ""


def resolve_secret_with_source(name, env=None, home_dir=None, check_keychain=True):
    """Resolve ``name`` and return ``(value, source_label)``; ``("", "")`` when nothing has it.

    Precedence (first hit wins): ``<HOTFIX_HOME>/secrets.json`` -> process environment ->
    workspace ``.env`` -> macOS Keychain. The file that the TUI credentials screen writes is
    first on purpose, so a key saved there takes effect even when an older value for the
    same name is still sitting in ``.env`` (which ``bin/hotfix`` exports into the environment).
    When the whole chain misses, each name in ``SECRET_ALIASES[name]`` is tried the same way
    (``GEMINI_API_KEY`` falls back to ``GOOGLE_API_KEY``).

    Every resolved value is registered in ``redact.REDACTIONS`` so it can never leak into
    transcripts, traces, artifacts, or SSE streams. ``source_label`` never contains the value.

    Ordinary OS variables (``HOME``, ``PATH``, ``SHELL``, and the rest of
    ``ORDINARY_OS_VARIABLES``) are refused outright: they are never credentials, and
    registering one would both embed ambient machine paths in a server spec and scrub
    that path everywhere it legitimately appears.
    """
    clean = str(name or "").lstrip("$").strip()
    if not clean:
        return "", ""
    if is_ordinary_os_variable(clean):
        return "", ""

    source_env = env if env is not None else os.environ
    register_env_secrets(source_env)

    file_secrets = _read_mode600_secrets(home_dir=home_dir)
    if file_secrets.get(clean):
        val = str(file_secrets[clean])
        register_secret_value(clean, val)
        return val, "secrets.json"

    if source_env.get(clean):
        val = str(source_env[clean])
        register_secret_value(clean, val)
        return val, "environment"

    ws_dotenv = os.path.join(os.getcwd(), ".env")
    if os.path.exists(ws_dotenv):
        found = ""
        try:
            with open(ws_dotenv, "r", encoding="utf-8") as handle:
                for raw in handle:
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, _, v = line.partition("=")
                    val = v.strip().strip('"').strip("'")
                    register_secret_value(k.strip(), val)
                    if k.strip() == clean and val and not found:
                        found = val
        except OSError:
            pass
        if found:
            return found, "workspace .env"

    if check_keychain:
        kc_val = _keychain_get(clean)
        if kc_val:
            register_secret_value(clean, kc_val)
            return kc_val, "Keychain"

    for alias in SECRET_ALIASES.get(clean, ()):
        alias_val, alias_source = resolve_secret_with_source(
            alias,
            env=env,
            home_dir=home_dir,
            check_keychain=check_keychain,
        )
        if alias_val:
            return alias_val, "%s (as %s)" % (alias_source, alias)
    return "", ""


def get_secret(name, env=None, home_dir=None, check_keychain=True):
    """Return the secret value for ``name`` (see ``resolve_secret_with_source`` for precedence)."""
    value, _ = resolve_secret_with_source(name, env=env, home_dir=home_dir, check_keychain=check_keychain)
    return value


def set_secret(name, value, home_dir=None):
    """Store ``name=value`` in ``0600`` ``<HOTFIX_HOME>/secrets.json`` and register for redaction."""
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("Secret name must be non-empty.")
    val = str(value or "")
    data = _read_mode600_secrets(home_dir=home_dir)
    data[clean] = val
    _write_mode600_secrets(data, home_dir=home_dir)
    register_secret_value(clean, val)


def delete_secret(name, home_dir=None):
    """Delete ``name`` from ``<HOTFIX_HOME>/secrets.json``; return True if removed."""
    clean = str(name or "").strip()
    data = _read_mode600_secrets(home_dir=home_dir)
    if clean not in data:
        return False
    del data[clean]
    _write_mode600_secrets(data, home_dir=home_dir)
    return True


def list_secret_names(home_dir=None):
    """Return sorted secret names stored in ``<HOTFIX_HOME>/secrets.json`` (never values)."""
    return sorted(_read_mode600_secrets(home_dir=home_dir).keys())


def scrubbed_subprocess_env(base_env=None, explicit_allow=None):
    """Build a child process environment with credential variables stripped and registered.

    Prevents ``bash_scoped``, ``run_checks``, or untrusted stdio MCP servers from exfiltrating
    ``OPENROUTER_API_KEY``, ``AI_SERVER_API_KEY``, or other ambient tokens via ``env`` / ``printenv``.
    """
    source = base_env if base_env is not None else os.environ
    register_env_secrets(source)
    allowed = set(explicit_allow or ())
    clean_env = {}
    for key, val in source.items():
        if key in allowed:
            clean_env[key] = val
        elif is_secret_env_name(key):
            register_secret_value(key, val)
        else:
            clean_env[key] = val
    return clean_env


def build_subprocess_env(config=None, base_env=None, explicit_allow=None, home_dir=None):
    """Build a child process environment according to the active execution profile.

    In ``eval`` (default), returns ``scrubbed_subprocess_env`` so benchmark trials remain
    isolated from host credentials. In ``interactive``, passes the ambient environment
    through (minus any user-configured ``shell_env_scrub`` variable names) while still
    registering credential-shaped values for output redaction. Keys stored only in
    ``~/.hotfix/secrets.json`` are never injected unless already present in ``base_env``
    or ``explicit_allow``.
    """
    source = base_env if base_env is not None else os.environ
    register_env_secrets(source)
    cfg = config if isinstance(config, dict) else {}
    profile = str(cfg.get("profile") or "eval").strip().lower()
    if profile != "interactive":
        return scrubbed_subprocess_env(base_env=source, explicit_allow=explicit_allow)

    scrub_names = {str(name).strip() for name in (cfg.get("shell_env_scrub") or []) if str(name).strip()}
    allowed = set(explicit_allow or ())
    child_env = {}
    for key, val in source.items():
        if key in scrub_names and key not in allowed:
            continue
        child_env[key] = val
    return child_env
