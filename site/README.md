# `hotfixcoder.com` Static Site and Installers

Static site assets for `https://hotfixcoder.com`:

- [`index.html`](index.html): Minimalist Slate & Warm Paper landing page with OS-tabbed install commands.
- [`install.sh`](install.sh): POSIX `sh` zero-prerequisite bootstrapper for macOS and Linux (`uv` + isolated Python 3.12 + `hotfix-coder` + `PATH` registration).
- [`install.ps1`](install.ps1): PowerShell 5.1+ / 7+ zero-prerequisite bootstrapper for Windows.
- [`version.json`](version.json): Machine-readable current version and install metadata.

## Deployment

Point Cloudflare Pages or GitHub Pages at this `site/` directory with custom domain `hotfixcoder.com`. Serve `install.sh` and `install.ps1` as `text/plain; charset=utf-8` with `Cache-Control: public, max-age=300` so installer updates propagate within 5 minutes.
