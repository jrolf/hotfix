# hotfix-lite

Lean install of one Hotfix harness generation. It depends on `hotfix-harness` only. It does not install the terminal interface, Studio, or `numpy`.

```bash
pip install hotfix-lite
```

A serverless caller uses `hotfix_lite.handler`. The handler reads secrets from the environment, writes state under `HOTFIX_HOME` (default `/tmp/hotfix`), and returns a plain dict.

To pack one frozen generation as a Lambda layer zip and a wheel:

```bash
hotfix generation pack neo-03a
```

The pack command writes `dist-lite/`. See [`docs/LEAN_INSTALL.md`](../../docs/LEAN_INSTALL.md).
