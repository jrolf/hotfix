# NEO extras

Features a NEO session offers beyond the loop. The kernel (`../neo/`) never imports this package; `session_factory.build_session` calls `build.build_extras` and hands the result to `NeoSession(extras=...)`. Eval and bare sessions get no interactive extras, so a scored run sees only the kernel.

| File | Owns |
| --- | --- |
| `build.py` | Assembles the `extras` dict: tools, prompt text, slash expansion, card answers, write guard |
| `toolkit.py` | Outcome dicts, output capping with a spill file, `thoughtflow.TOOL` adaptation |
| `interact.py` | Question cards: suspend the turn and resume on the answer |
| `keys.py` | Key tools, key cards, output masking, the shell reference guard |
| `web_tools.py` | `web_search` and `web_fetch` (ports in `tools/web.py`) |
| `mcp_tools.py` | MCP status, search, call, and `manage_mcp` |
| `importer.py` | Cursor and Claude Code discovery and import |
| `home.py` | No loose files in the home folder or other unchosen folders |
| `conversation.py` | `ask_user`, `propose_plan`, `suggest_next_steps`, `offer_mode_switch`, `set_workspace` |
| `identity.py` | Soul, harness block, client identity layer, `@identity/` alias, and the per-turn reminder beside each message |
| `steer.py` | The quick reply to a message sent while the agent works |
| `agents.py` | Person- and project-defined agents |
| `capabilities.py` | `manage_skill` for skills, rules, tools, and agents |
| `custom_tools.py` | Checked, freshly loaded tool files |
| `import_tool.py` | `import_setup` |
| `selftools.py` | `introspect_self`, `lookup_trace`, `manage_version` |
| `restore.py` | File checkpoints, restore preview and restore, the `checkpoint` and `restore_checkpoint` tools |
| `gitrees.py` | Tree capture and restore that leave the index and history alone |
| `worktrees.py` | A separate copy per writing clone, three-way merge back, path leases without git |

To add a feature, write a module here and register it in `build.py` on `session.extra_providers`, `session.prefix_parts`, or `session.resume_handlers`.
