# Install and uninstall scripts

These are the scripts published at `https://hotfixcoder.com`. Anyone can read them before piping one into a shell. The website and brand pages are maintained separately and are not in this repository.

- [`install.sh`](install.sh): POSIX `sh` zero-prerequisite bootstrapper for macOS and Linux (`uv` + isolated Python 3.12 + `hotfix-coder`, which includes Hotfix Studio, + `PATH` registration). Pass `--without-studio` to leave the browser IDE out. A piped installer cannot change the `PATH` of the terminal that launched it, so when that terminal does not already search `~/.local/bin`, an interactive run ends by replacing itself with a fresh login shell (`exec "$SHELL" -l`) whose `PATH` includes it. `hotfix` then works on the very next line, and `exit` returns to the previous shell. Non-interactive runs (CI, scripts) print the one-line `export PATH=...` fix instead. On a Mac without Apple's Command Line Tools (`xcode-select -p` fails), `/usr/bin/install_name_tool` is a stub that pops an "install developer tools" dialog when `uv` patches its downloaded Python, so the installer puts a quiet stand-in first on `PATH` for the `uv` steps only and removes it before finishing.
- [`install.ps1`](install.ps1): PowerShell 5.1+ / 7+ zero-prerequisite bootstrapper for Windows, with the same `--without-studio` flag.
- [`uninstall.sh`](uninstall.sh): POSIX removal script. `--yes` removes the program and keeps `~/.hotfix`. `--yes --purge` also deletes that directory.
- [`uninstall.ps1`](uninstall.ps1): PowerShell removal script with the same `--yes` and `--purge` behavior.
- [`version.json`](version.json): Machine-readable current version and install metadata. `scripts/release.py` writes the release version here.

The public commands stay the same:

```sh
curl -fsSL https://hotfixcoder.com/install.sh | sh
irm https://hotfixcoder.com/install.ps1 | iex
```

## Reset on another machine

Keep chats and credentials, then install again:

```sh
curl -fsSL https://hotfixcoder.com/uninstall.sh | sh -s -- --yes
curl -fsSL https://hotfixcoder.com/install.sh | sh
```

Delete `~/.hotfix` as well, so the next install behaves like a first install:

```sh
curl -fsSL https://hotfixcoder.com/uninstall.sh | sh -s -- --yes --purge
curl -fsSL https://hotfixcoder.com/install.sh | sh
```

Once the installed package includes the CLI commands, the same split is `hotfix uninstall --yes` and `hotfix nuke --yes`. Both leave `uv` and the Python runtime installed.
