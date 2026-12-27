#!/bin/sh
# Remove the Hotfix program from macOS or Linux.
# Keeps ~/.hotfix (credentials and chats) unless --purge is passed.
#
# Usage:
#   curl -fsSL https://hotfixcoder.com/uninstall.sh | sh -s -- --yes
#   curl -fsSL https://hotfixcoder.com/uninstall.sh | sh -s -- --yes --purge
#   sh uninstall.sh --dry-run
set -eu

YES=0
PURGE=0
DRY=0

say() {
    printf '%s\n' "$*"
}

err() {
    printf 'hotfix uninstall: %s\n' "$*" >&2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --yes) YES=1 ;;
        --purge) PURGE=1 ;;
        --dry-run) DRY=1 ;;
        -h|--help)
            say "Usage: uninstall.sh [--yes] [--dry-run] [--purge]"
            say "Remove the Hotfix program. ~/.hotfix is kept unless --purge is set."
            say "A later install without --purge wakes up with the same credentials and chats."
            exit 0
            ;;
        *)
            err "Unknown option: $1"
            exit 2
            ;;
    esac
    shift
done

data_dir="${HOTFIX_HOME:-$HOME/.hotfix}"
legacy_dir="$HOME/.tfc"
uv_tool="$HOME/.local/share/uv/tools/hotfix-coder"
pipx_venv="$HOME/.local/pipx/venvs/hotfix-coder"
local_bin="$HOME/.local/bin"

say "Hotfix uninstall"
say "Program removal:"
planned=0
if [ -d "$uv_tool" ]; then
    say "  uv tool uninstall hotfix-coder"
    planned=1
fi
if [ -d "$pipx_venv" ]; then
    say "  pipx uninstall hotfix-coder"
    planned=1
fi
if command -v brew >/dev/null 2>&1; then
    say "  brew uninstall hotfix (only when the hotfix formula is installed)"
    planned=1
fi
if [ "$planned" -eq 0 ]; then
    say "  no packaged install found under $HOME"
fi

say "Shims:"
shim_found=0
for name in hotfix hfx hotfix.exe hfx.exe; do
    shim="$local_bin/$name"
    if [ -e "$shim" ] || [ -L "$shim" ]; then
        say "  $shim"
        shim_found=1
    fi
done
if [ "$shim_found" -eq 0 ]; then
    say "  none"
fi

if [ "$PURGE" -eq 1 ]; then
    say "User data to delete:"
    say "  $data_dir"
    if [ -f "$legacy_dir/secrets.json" ] || [ -f "$legacy_dir/settings.json" ]; then
        say "  $legacy_dir"
    fi
else
    say "User data kept: $data_dir"
fi
say "Left in place: uv, the Python runtime, shell startup files, and any source checkout."

if [ "$DRY" -eq 1 ]; then
    say "Dry run. Nothing was removed."
    exit 0
fi

if [ "$YES" -eq 0 ]; then
    say "Nothing was removed. Re-run with: --yes"
    exit 2
fi

# The routines scheduler is an entry in the operating system, so it would outlive the
# program. It is removed here without calling Hotfix, which may already be broken.
routines="com.hotfix.routines"
agent="$HOME/Library/LaunchAgents/$routines.plist"
if [ -f "$agent" ]; then
    launchctl bootout "gui/$(id -u)/$routines" >/dev/null 2>&1 || true
    rm -f "$agent"
    say "Removed the routines scheduler."
fi
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
if [ -f "$units/$routines.timer" ]; then
    systemctl --user disable --now "$routines.timer" >/dev/null 2>&1 || true
    rm -f "$units/$routines.timer" "$units/$routines.service"
    say "Removed the routines scheduler."
fi
if command -v crontab >/dev/null 2>&1; then
    if crontab -l 2>/dev/null | grep -q "# hotfix routines $routines\$"; then
        crontab -l 2>/dev/null | { grep -v "# hotfix routines $routines\$" || true; } | crontab -
        say "Removed the routines scheduler."
    fi
fi

# Tool commands run only after --yes. A missing formula is not a failure:
# `brew list` exiting non-zero just means Homebrew does not own Hotfix.
if [ -d "$uv_tool" ] && command -v uv >/dev/null 2>&1; then
    say "Running: uv tool uninstall hotfix-coder"
    uv tool uninstall hotfix-coder
fi

if [ -d "$pipx_venv" ] && command -v pipx >/dev/null 2>&1; then
    say "Running: pipx uninstall hotfix-coder"
    pipx uninstall hotfix-coder
fi

if command -v brew >/dev/null 2>&1; then
    if brew list --formula hotfix >/dev/null 2>&1; then
        say "Running: brew uninstall hotfix"
        brew uninstall hotfix
    fi
fi

for name in hotfix hfx hotfix.exe hfx.exe; do
    shim="$local_bin/$name"
    if [ -e "$shim" ] || [ -L "$shim" ]; then
        rm -f "$shim"
        say "Removed shim: $shim"
    fi
done

if [ "$PURGE" -eq 0 ]; then
    say "User data kept: $data_dir"
    say "Left in place: uv, the Python runtime, shell startup files, and any source checkout."
    exit 0
fi

# Refuse to delete the account home, the filesystem root, or a symlink that
# might point at a source checkout. Only the data directory itself goes away.
case "$data_dir" in
    ""|/|"$HOME")
        err "Refused to delete $data_dir"
        exit 1
        ;;
esac
if [ -L "$data_dir" ]; then
    err "Refused to delete symlink $data_dir"
    exit 1
fi
if [ -d "$data_dir" ]; then
    rm -rf "$data_dir"
    say "Deleted user data: $data_dir"
else
    say "User data already absent: $data_dir"
fi

if [ -L "$legacy_dir" ]; then
    err "Refused to delete symlink $legacy_dir"
    exit 1
fi
if [ -f "$legacy_dir/secrets.json" ] || [ -f "$legacy_dir/settings.json" ]; then
    rm -rf "$legacy_dir"
    say "Deleted user data: $legacy_dir"
fi

say "Left in place: uv, the Python runtime, shell startup files, and any source checkout."
exit 0
