"""CLI entry for Hotfix Studio."""

import argparse
import json
import sys
import threading
import webbrowser
from pathlib import Path

from hotfix_studio import server


def _is_loopback(host):
    return str(host or "").strip() in ("127.0.0.1", "localhost", "::1")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hotfix-studio", description="Hotfix Studio browser IDE")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765, help="TCP port (0 = ephemeral)")
    parser.add_argument("--workspace", default=".", help="Workspace directory")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--doctor", action="store_true", help="Print loopback, credential, and local-model checks")
    args = parser.parse_args(argv)

    ws = str(Path(args.workspace).expanduser().resolve())
    if args.self_check:
        print(json.dumps(server.self_check(ws), indent=2))
        return 0
    if args.doctor:
        report = server.doctor_report(ws)
        for line in report["lines"]:
            print(line)
        return 0 if report["ok"] else 1

    host = args.host
    if not _is_loopback(host) and not args.allow_remote:
        sys.stderr.write("Refusing non-loopback bind without --allow-remote.\n")
        return 2

    port = int(args.port)
    httpd, state = server.create_server(ws, port=port, host=host)
    bound_port = httpd.server_address[1]
    url = "http://%s:%d/?csrf=%s" % (host if host != "0.0.0.0" else "127.0.0.1", bound_port, state.csrf_token)
    server.log_flight("LISTEN", url)
    if not args.no_browser and _is_loopback(host):
        threading.Thread(target=lambda: webbrowser.open(url), daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        server.log_flight("SHUTDOWN", "Ctrl+C")
    finally:
        state.sessions.close()
        httpd.shutdown()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())