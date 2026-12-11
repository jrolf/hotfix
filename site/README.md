# `hotfixcoder.com` Static Site and Installers

Static site assets for `https://hotfixcoder.com`:

- [`index.html`](index.html): Minimalist Slate & Warm Paper landing page with OS-tabbed install commands.
- [`install.sh`](install.sh): POSIX `sh` zero-prerequisite bootstrapper for macOS and Linux (`uv` + isolated Python 3.12 + `hotfix-coder` + `PATH` registration).
- [`install.ps1`](install.ps1): PowerShell 5.1+ / 7+ zero-prerequisite bootstrapper for Windows.
- [`uninstall.sh`](uninstall.sh): POSIX removal script. `--yes` removes the program and keeps `~/.hotfix`. `--yes --purge` also deletes that directory.
- [`uninstall.ps1`](uninstall.ps1): PowerShell removal script with the same `--yes` and `--purge` behavior.
- [`version.json`](version.json): Machine-readable current version and install metadata.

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

## Deployment

Point Cloudflare Pages or GitHub Pages at this `site/` directory with custom domain `hotfixcoder.com`. Serve `install.sh`, `install.ps1`, `uninstall.sh`, and `uninstall.ps1` as `text/plain; charset=utf-8` with `Cache-Control: public, max-age=300` so installer updates propagate within 5 minutes.
