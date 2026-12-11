# `hotfixcoder.com` Static Site and Installers

Static site assets for `https://hotfixcoder.com`:

- [`index.html`](index.html): Swiss Spec landing page with OS-tabbed install commands, three-environment overview, and verified performance highlights.
- [`benchmarks.html`](benchmarks.html): Interactive SAGE-50-V1 harness-by-model matrix with CSV download and dataset request form.
- [`architecture.html`](architecture.html): Self-evolving pure-Python kernel, AWS Lambda footprint, and Docker container metrics.
- [`docs.html`](docs.html): CLI command reference, local model setup, and clean uninstall guide.
- [`styles.css`](styles.css): Shared stylesheet with a fluid reading gutter and heading sizes. The header reflows at 1100px, the hero stacks at 960px, and compact layouts at 640px use shorter nav labels and give the install command its own full row. The visible command can wrap, but copying preserves its exact text. Tables wrapped in `class="table-wrap table-cards"` render one card per row in the compact layout. Set `data-label` on new cells so the cards can show their column names.
- [`data/`](data/sage50_v1_matrix.csv): Static `sage50_v1_matrix.json`, `sage50_v1_matrix.csv`, and `benchmarks-ui.js` for client-side matrix filtering.
- [`install.sh`](install.sh): POSIX `sh` zero-prerequisite bootstrapper for macOS and Linux (`uv` + isolated Python 3.12 + `hotfix-coder`, which includes Hotfix Studio, + `PATH` registration). Pass `--without-studio` to leave the browser IDE out.
- [`install.ps1`](install.ps1): PowerShell 5.1+ / 7+ zero-prerequisite bootstrapper for Windows, with the same `--without-studio` flag.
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
