# CodeMirror 6 bundle

`codemirror.js` is a self-hosted ES module. It exports `mountEditor(parent, doc, language, onChange)` and includes the Python, JavaScript, TypeScript, JSON, Markdown, CSS, HTML, Rust, and Go grammars.

The file is produced with esbuild from the `@codemirror/*` packages. Studio does not run npm at install time. If the bundle is missing, `editor.js` falls back to a textarea with the same save and selection commands.

Rebuild from a temporary directory, not from this package:

```bash
npx esbuild entry.js --bundle --format=esm --platform=browser --outfile=codemirror.js
```

`entry.js` imports `@codemirror/view`, `@codemirror/state`, `@codemirror/language`, `@codemirror/commands`, and the language packages listed above, then exports `mountEditor`.
