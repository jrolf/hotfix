#!/bin/sh
# Hotfix Coder zero-prerequisite installer for macOS and Linux.
# Usage: curl -fsSL https://hotfixcoder.com/install.sh | sh
set -eu

PACKAGE_NAME="hotfix-coder"
PYTHON_VERSION="3.12"

say() {
    printf '%s\n' "$*"
}

err() {
    printf 'hotfix install error: %s\n' "$*" >&2
}

fetch_to_stdout() {
    url="$1"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$url"
        return $?
    fi
    if command -v wget >/dev/null 2>&1; then
        wget -qO- "$url"
        return $?
    fi
    err "Neither curl nor wget is installed. Install curl and re-run this script."
    return 1
}

ensure_local_bin_in_path() {
    for bin_dir in "$HOME/.local/bin" "$HOME/.cargo/bin"; do
        if [ -d "$bin_dir" ]; then
            case ":${PATH}:" in
                *":${bin_dir}:"*) ;;
                *) PATH="${bin_dir}:${PATH}" ;;
            esac
        fi
    done
    export PATH
}

os_name="$(uname -s 2>/dev/null || echo unknown)"
arch_name="$(uname -m 2>/dev/null || echo unknown)"
say "Installing ${PACKAGE_NAME} (${os_name} ${arch_name})..."

ensure_local_bin_in_path

if ! command -v uv >/dev/null 2>&1; then
    say "Installing uv runtime manager (handles Python ${PYTHON_VERSION} automatically)..."
    UV_PRINT_QUIET=1
    export UV_PRINT_QUIET
    fetch_to_stdout "https://astral.sh/uv/install.sh" | sh
    ensure_local_bin_in_path
fi

if ! command -v uv >/dev/null 2>&1; then
    err "uv was installed, but could not be found on PATH."
    err "Run: export PATH=\"\$HOME/.local/bin:\$PATH\" and re-run this installer."
    exit 1
fi

say "Installing ${PACKAGE_NAME} into an isolated Python ${PYTHON_VERSION} environment..."
uv tool install --python "${PYTHON_VERSION}" --upgrade "${PACKAGE_NAME}"
# Standalone CPython from uv does not ship the system zoneinfo database.
# thoughtflow imports America/Bogota at startup, so tzdata must live in the tool env.
tool_python="$HOME/.local/share/uv/tools/${PACKAGE_NAME}/bin/python"
if [ -x "${tool_python}" ]; then
    uv pip install --python "${tool_python}" tzdata
fi
uv tool update-shell >/dev/null 2>&1 || true

target_bin="$HOME/.local/bin/hotfix"
say ""
if [ -x "${target_bin}" ]; then
    say "Hotfix Coder is installed: ${target_bin}"
else
    say "Hotfix Coder installation finished."
fi

case ":${ORIGINAL_PATH:-$PATH}:" in
    *":$HOME/.local/bin:"*)
        say "Next step: run 'hotfix' to connect OpenRouter or a local model server."
        ;;
    *)
        say "To use 'hotfix' in this terminal right now, run:"
        say "  export PATH=\"\$HOME/.local/bin:\$PATH\""
        say "  hotfix"
        say "(New terminal windows will already have ~/.local/bin on PATH.)"
        ;;
esac
