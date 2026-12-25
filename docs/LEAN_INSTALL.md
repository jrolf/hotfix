# Lean install

A lean install carries one harness generation and no terminal interface. It is meant for a serverless function, a container, or any place that should not pull Textual, Rich, Studio, or the generation bundles.

## Two ways in

```bash
pip install hotfix-lite
hotfix generation pack neo-03a
```

`pip install hotfix-lite` installs the default generation's harness adapter. `hotfix generation pack <id>` writes three files into `./dist-lite/`:

- `hotfix-lite-<id>-layer.zip` is an AWS Lambda layer. The packages sit under `python/`.
- `hotfix_lite-<version>+<id>-py3-none-any.whl` is the same content as a wheel, for a container or another serverless platform.
- `MANIFEST.json` records the generation id, `source_hash`, file list, unpacked size, and import time.

The packed harness is copied byte for byte from `generations/<id>/`, or from the live package when the id is the installed default. The adapter `hotfix_lite` sits beside that harness. A frozen generation is not edited, so its recorded hash still describes the packed harness.

## Lambda layer

Publish the zip as a layer, attach it to the function, and set the handler to `hotfix_lite.handler`. The function needs a writable `/tmp`, which Lambda provides. Set `HOTFIX_HOME` to a directory under `/tmp` if the default `/tmp/hotfix` is not what you want.

```python
import boto3

client = boto3.client("lambda")
with open("dist-lite/hotfix-lite-neo-03a-layer.zip", "rb") as handle:
    client.publish_layer_version(
        LayerName="hotfix-lite-neo-03a",
        Content={"ZipFile": handle.read()},
        CompatibleRuntimes=["python3.12"],
    )
```

The event is a dict with `prompt` and optional `cwd`, `model`, `provider`, and `hotfix_home`. The handler returns a dict with `ok` and the turn result.

## Runtime rules

- Only the home directory is written. Sessions stay in that directory for the invocation.
- Secrets come from environment variables. The handler does not read a secrets file from a home directory it cannot write.
- The eval profile is used so a turn does not leave jobs running after the reply.
- When the runtime reports remaining time, the harness trial wall is set from that budget.
- Generation switching, the forge, self-update, and onboarding are not part of this install.
- A packed artifact installs the `hotfix_harness` import name, so it cannot share an environment with a full `hotfix-harness` install.

`numpy` is optional. The lean install does not require it. Vector search falls back to lexical scoring when `numpy` is absent.
