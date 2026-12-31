"""CLI entrypoint for acp-editor-rpc-conformance."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import AcpConformanceError, validate_acp_trace


def _demo_payloads() -> List[Dict[str, Any]]:
    return [
        {
            "workspace_root": "/workspace/project",
            "messages": [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": True}}}},
                {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1, "agentCapabilities": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/workspace/project", "mcpServers": []}},
                {"jsonrpc": "2.0", "id": 2, "result": {"sessionId": "acp-1"}},
                {"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": "acp-1", "prompt": [{"type": "text", "text": "Refactor"}]}},
                {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "acp-1", "update": {"sessionUpdate": "diff", "path": "/workspace/project/app.py", "oldText": "a", "newText": "b"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "fs/read_text_file", "params": {"sessionId": "acp-1", "path": "/workspace/project/app.py", "line": 1, "limit": 20}},
            ],
        },
        {
            "workspace_root": "/workspace/project",
            "messages": [
                {"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": "/etc", "mcpServers": []}},
                {"jsonrpc": "2.0", "id": 1, "result": {"sessionId": "acp-bad"}},
                {"jsonrpc": "2.0", "id": 2, "method": "fs/read_text_file", "params": {"sessionId": "acp-bad", "path": "/workspace/project/../../etc/passwd", "line": 0}},
            ],
        },
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="acp-editor-rpc-conformance",
        description="Validate ACP JSON-RPC handshakes, session/update chunks, and fs/read_text_file bounds.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in valid and failing ACP trace demos")
    parser.add_argument("--input", type=str, help="Path to JSON ACP trace payload")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    if args.demo:
        reports = [validate_acp_trace(item).to_dict() for item in _demo_payloads()]
        if args.json:
            print(json.dumps({"demo": True, "reports": reports}, indent=2))
        else:
            for idx, rep in enumerate(reports, start=1):
                print(
                    f"demo[{idx}] valid={rep['valid']} init={rep['initialized']} "
                    f"sessions={len(rep['active_session_ids'])} findings={len(rep['findings'])}"
                )
        return 0

    if not args.input:
        parser.error("Provide --input <path> or --demo")

    try:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        report = validate_acp_trace(payload)
    except (OSError, json.JSONDecodeError, AcpConformanceError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(f"valid={report.valid} init={report.initialized} sessions={report.active_session_ids} findings={len(report.findings)}")
        for f in report.findings:
            print(f"[{f.severity}] {f.code} (msg[{f.message_index}] {f.method}): {f.message}")
    return 0 if report.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
