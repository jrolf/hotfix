# Hotfix Studio tests

Run from this directory:

```bash
PYTHONPATH=../src:/path/to/hotfix-harness/src python -m unittest discover -s . -p 'test_*.py'
```

The suite covers workspace jail and arena scratch copies, loopback gateway budgets and redaction, Hotfix JSONL RPC (scripted harness), ACP fake agent sessions, HTTP CSRF enforcement, and optional `node` reducer assertions.