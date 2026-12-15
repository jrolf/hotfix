#!/bin/sh
# Hotfix Coder zero-prerequisite installer for macOS and Linux.
# Usage: curl -fsSL https://hotfixcoder.com/install.sh | sh
#        curl -fsSL https://hotfixcoder.com/install.sh | sh -s -- --without-studio
# When the launching terminal cannot see ~/.local/bin yet, an interactive run
# ends inside a fresh login shell so 'hotfix' works on the next line.
set -eu

# PATH exactly as the person's terminal sees it. ensure_local_bin_in_path below
# prepends ~/.local/bin to this script's own PATH so it can find uv, so the
# final "can this window run hotfix yet" check must read this untouched copy.
ORIGINAL_PATH="${PATH}"

PACKAGE_NAME="hotfix-coder"
PYTHON_VERSION="3.12"
WITHOUT_STUDIO=0

say() {
    printf '%s\n' "$*"
}

err() {
    printf 'hotfix install error: %s\n' "$*" >&2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --without-studio) WITHOUT_STUDIO=1 ;;
        -h|--help)
            say "Usage: install.sh [--without-studio]"
            say "Install Hotfix Coder and Hotfix Studio."
            say "Pass --without-studio on a headless machine to leave the browser IDE out."
            say "Run 'hotfix' for the terminal, or 'hotfix studio' for the browser IDE."
            exit 0
            ;;
        *)
            err "Unknown option: $1"
            exit 2
            ;;
    esac
    shift
done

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

# On a Mac without Apple's Command Line Tools, /usr/bin/install_name_tool is a
# stub that pops an "install command line developer tools" dialog. uv runs
# install_name_tool from PATH to patch the Python it downloads. That patch only
# matters when compiling native extensions into this private Python, which
# Hotfix never does, so a stand-in that succeeds quietly keeps both the dialog
# and uv's warning away. It lives in this run's own temp folder and is removed
# before the script hands off or exits.
DEV_TOOLS_SHIM_DIR=""

remove_dev_tools_shim() {
    if [ -n "${DEV_TOOLS_SHIM_DIR}" ]; then
        rm -f "${DEV_TOOLS_SHIM_DIR}/install_name_tool"
        rmdir "${DEV_TOOLS_SHIM_DIR}" 2>/dev/null || true
        DEV_TOOLS_SHIM_DIR=""
    fi
}

if [ "${os_name}" = "Darwin" ] && ! xcode-select -p >/dev/null 2>&1; then
    DEV_TOOLS_SHIM_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hotfix-install.XXXXXX")"
    printf '#!/bin/sh\nexit 0\n' > "${DEV_TOOLS_SHIM_DIR}/install_name_tool"
    chmod 755 "${DEV_TOOLS_SHIM_DIR}/install_name_tool"
    PATH="${DEV_TOOLS_SHIM_DIR}:${PATH}"
    export PATH
    trap remove_dev_tools_shim EXIT
fi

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
if [ "$WITHOUT_STUDIO" -eq 1 ]; then
    # Studio is a normal dependency, so the tool install above includes it.
    # Remove it from this environment and remember the choice outside the tool
    # tree. hotfix update reads the marker and removes Studio again after upgrade.
    if [ -x "${tool_python}" ]; then
        say "Headless install: removing Hotfix Studio from the tool environment."
        uv pip uninstall --python "${tool_python}" hotfix-studio || true
    fi
    marker_home="${HOTFIX_HOME:-$HOME/.hotfix}"
    mkdir -p "${marker_home}"
    : > "${marker_home}/no-studio"
    say "Hotfix Studio will stay uninstalled across 'hotfix update'."
fi
uv tool update-shell >/dev/null 2>&1 || true
# Every uv step is done. Remove the stand-in now, because the shell handoff
# below uses exec, and an EXIT trap never runs across exec.
remove_dev_tools_shim

target_bin="$HOME/.local/bin/hotfix"
say ""
if [ -x "${target_bin}" ]; then
    say "Hotfix Coder is installed: ${target_bin}"
else
    say "Hotfix Coder installation finished."
fi

say_next_step() {
    if [ "$WITHOUT_STUDIO" -eq 1 ]; then
        say "Next step: run 'hotfix' to connect OpenRouter or a local model server."
    else
        say "Next step: run 'hotfix' for the terminal, or 'hotfix studio' for the browser IDE."
    fi
}

# True when a person is watching a real terminal. Scripted and CI installs
# fail this check and never get a shell swapped in underneath them.
interactive_terminal() {
    [ -t 1 ] || return 1
    [ -n "${SHELL:-}" ] && [ -x "${SHELL}" ] || return 1
    ( : </dev/tty ) 2>/dev/null
}

# A piped installer runs in a child process and cannot change the PATH of the
# terminal that launched it. When that terminal does not already search
# ~/.local/bin, replace this installer process with a fresh login shell that
# does, so 'hotfix' works on the very next line. The new shell sits one level
# above the old one; 'exit' returns to it instead of closing the window.
case ":${ORIGINAL_PATH}:" in
    *":$HOME/.local/bin:"*)
        say_next_step
        ;;
    *)
        if interactive_terminal; then
            say "Opening a fresh shell in this window so 'hotfix' works right away."
            say "(Type 'exit' later to return to your previous shell.)"
            say_next_step
            # Pass ~/.local/bin explicitly. macOS path_helper keeps inherited
            # entries, so this holds even if the shell profile update failed.
            PATH="$HOME/.local/bin:${ORIGINAL_PATH}"
            export PATH
            unset UV_PRINT_QUIET
            # stdin is the curl pipe, so the new shell must read the terminal.
            exec "${SHELL}" -l </dev/tty
        fi
        say "One more step: this terminal window cannot see 'hotfix' yet."
        say "Paste this line once, then run hotfix:"
        say ""
        say "  export PATH=\"\$HOME/.local/bin:\$PATH\""
        say ""
        if [ "$WITHOUT_STUDIO" -eq 1 ]; then
            say "Then: hotfix"
        else
            say "Then: hotfix   (terminal)   or   hotfix studio   (browser IDE)"
        fi
        say "New terminal windows find 'hotfix' on their own."
        ;;
esac
