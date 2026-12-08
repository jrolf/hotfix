"""Minimal embedded session using hotfix-harness (no TUI, no network)."""

from hotfix_harness import DEFAULT_CONFIG, build_session, load_config


def main():
    config = load_config(overrides={**DEFAULT_CONFIG, "bare": True})
    session = build_session(cwd=".", config=config, session_id="example")
    print("wired", session.session_id, "with", len(session.tools), "tools")


if __name__ == "__main__":
    main()
