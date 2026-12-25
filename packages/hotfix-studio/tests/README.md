# Hotfix Studio tests

The governing rule for what may enter this suite is [`docs/TESTING.md`](../../../docs/TESTING.md). New tests are `unittest.TestCase` methods. Child-process JSONL RPC roundtrips and ACP fake-agent sessions stay out of this battery.

Run from this directory:

```bash
PYTHONPATH=../src:/path/to/hotfix-harness/src python -m unittest discover -s . -p 'test_*.py'
```

The suite covers workspace jail and arena scratch copies, search and symbol outline, inline rewrite and hunk apply, loopback gateway budgets and redaction, driver mode catalogs, HTTP CSRF enforcement, Connect Model responses that do not echo secrets, and optional `node` reducer assertions. The live Hotfix JSONL RPC roundtrip and ACP fake-agent session were removed from this unit battery.