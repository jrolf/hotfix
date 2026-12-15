# `hotfixcoder.com` Static Site and Installers

Static site assets for `https://hotfixcoder.com`:

- [`index.html`](index.html): Swiss Spec landing page with OS-tabbed install commands, three-environment overview, and verified performance highlights.
- [`benchmarks.html`](benchmarks.html): Interactive SAGE-50-V1 harness-by-model matrix with CSV download and dataset request form.
- [`architecture.html`](architecture.html): Self-evolving pure-Python kernel, AWS Lambda footprint, and Docker container metrics.
- [`docs.html`](docs.html): CLI command reference, local model setup, and clean uninstall guide.
- [`styles.css`](styles.css): Shared stylesheet with a fluid reading gutter and heading sizes. The header reflows at 1100px, the hero stacks at 960px, and compact layouts at 640px use shorter nav labels and give the install command its own full row. The visible command can wrap, but copying preserves its exact text. Tables wrapped in `class="table-wrap table-cards"` render one card per row in the compact layout. Set `data-label` on new cells so the cards can show their column names.
- [`data/`](data/sage50_v1_matrix.csv): Static `sage50_v1_matrix.json`, `sage50_v1_matrix.csv`, and `benchmarks-ui.js` for client-side matrix filtering.
- [`install.sh`](install.sh): POSIX `sh` zero-prerequisite bootstrapper for macOS and Linux (`uv` + isolated Python 3.12 + `hotfix-coder`, which includes Hotfix Studio, + `PATH` registration). Pass `--without-studio` to leave the browser IDE out. A piped installer cannot change the `PATH` of the terminal that launched it, so when that terminal does not already search `~/.local/bin`, an interactive run ends by replacing itself with a fresh login shell (`exec "$SHELL" -l`) whose `PATH` includes it. `hotfix` then works on the very next line, and `exit` returns to the previous shell. Non-interactive runs (CI, scripts) print the one-line `export PATH=...` fix instead. On a Mac without Apple's Command Line Tools (`xcode-select -p` fails), `/usr/bin/install_name_tool` is a stub that pops an "install developer tools" dialog when `uv` patches its downloaded Python, so the installer puts a quiet stand-in first on `PATH` for the `uv` steps only and removes it before finishing.
- [`install.ps1`](install.ps1): PowerShell 5.1+ / 7+ zero-prerequisite bootstrapper for Windows, with the same `--without-studio` flag.
- [`uninstall.sh`](uninstall.sh): POSIX removal script. `--yes` removes the program and keeps `~/.hotfix`. `--yes --purge` also deletes that directory.
- [`uninstall.ps1`](uninstall.ps1): PowerShell removal script with the same `--yes` and `--purge` behavior.
- [`version.json`](version.json): Machine-readable current version and install metadata.
- [`robots.txt`](robots.txt) and [`sitemap.xml`](sitemap.xml): Crawl rules and the four public pages. Installers, `version.json`, the CSV, and the 404 page stay out of the sitemap.
- [`404.html`](404.html): HTML not-found page with `noindex`. CloudFront serves it, with status 404, for missing objects.
- [`og-image.png`](og-image.png), [`favicon.svg`](favicon.svg), [`favicon.ico`](favicon.ico), [`apple-touch-icon.png`](apple-touch-icon.png), and [`site.webmanifest`](site.webmanifest): Share card, tab icons, and manifest. They are not placed in the page layout.

## Search engines

After a production deploy, register the property `https://hotfixcoder.com/` in Google Search Console and Bing Webmaster Tools. Submit `https://hotfixcoder.com/sitemap.xml` and request indexing for `/`, `/benchmarks.html`, `/architecture.html`, and `/docs.html`. This step needs those accounts. When the public copy changes, bump `lastmod` in `sitemap.xml` in the same change.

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

Production deploys through `scripts/deploy_site.py`. It validates the SEO head and crawl files, uploads this directory to S3, keeps the www-to-apex redirect and security headers on the CloudFront distribution, and invalidates the changed paths. Serve `install.sh`, `install.ps1`, `uninstall.sh`, and `uninstall.ps1` as `text/plain; charset=utf-8` with `Cache-Control: public, max-age=300` so installer updates propagate within 5 minutes.
