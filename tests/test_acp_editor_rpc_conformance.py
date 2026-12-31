import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from acp_editor_rpc_conformance import (
    AcpConformanceError,
    __version__,
    is_path_within_workspace,
    validate_acp_trace,
)
from acp_editor_rpc_conformance.cli import main


class TestAcpEditorRpcConformance(unittest.TestCase):
    def test_valid_session_trace(self):
        self.assertEqual(__version__, "0.1.0")
        rep = validate_acp_trace(
            {
                "workspace_root": "/repo/app",
                "messages": [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
                    {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1}},
                    {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/repo/app", "mcpServers": []}},
                    {"jsonrpc": "2.0", "id": 2, "result": {"sessionId": "s1"}},
                    {"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": "s1", "prompt": [{"type": "text", "text": "hi"}]}},
                    {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "plan", "entries": [{"content": "Read", "status": "completed"}]}}},
                    {"jsonrpc": "2.0", "id": 4, "method": "fs/read_text_file", "params": {"sessionId": "s1", "path": "src/main.py", "line": 1, "limit": 100}},
                ],
            }
        )
        self.assertTrue(rep.valid)
        self.assertTrue(rep.initialized)
        self.assertEqual(rep.active_session_ids, ["s1"])
        self.assertEqual(rep.update_count, 1)
        self.assertEqual(rep.fs_call_count, 1)

    def test_session_new_before_initialize_fails(self):
        rep = validate_acp_trace(
            {
                "workspace_root": "/repo/app",
                "messages": [
                    {"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": "/repo/app", "mcpServers": []}},
                    {"jsonrpc": "2.0", "id": 1, "result": {"sessionId": "s1"}},
                ],
            }
        )
        self.assertFalse(rep.valid)
        self.assertIn("SESSION_NEW_BEFORE_INITIALIZE", {f.code for f in rep.findings})

    def test_path_traversal_blocked(self):
        self.assertTrue(is_path_within_workspace("/repo/app", "/repo/app/a/b.py"))
        self.assertFalse(is_path_within_workspace("/repo/app", "/repo/app/../../etc/shadow"))
        self.assertFalse(is_path_within_workspace("/repo/app", "/repo/app-other/secret.py"))

        rep = validate_acp_trace(
            {
                "workspace_root": "/repo/app",
                "messages": [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
                    {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1}},
                    {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/repo/app"}},
                    {"jsonrpc": "2.0", "id": 2, "result": {"sessionId": "s1"}},
                    {"jsonrpc": "2.0", "id": 3, "method": "fs/read_text_file", "params": {"sessionId": "s1", "path": "../secrets.txt", "line": 0, "limit": -5}},
                ],
            }
        )
        self.assertFalse(rep.valid)
        codes = {f.code for f in rep.findings}
        self.assertIn("FS_PATH_TRAVERSAL_OUT_OF_BOUNDS", codes)
        self.assertIn("INVALID_READ_LINE", codes)
        self.assertIn("INVALID_READ_LIMIT", codes)

    def test_invalid_plan_and_diff_chunks(self):
        rep = validate_acp_trace(
            {
                "workspace_root": "/repo/app",
                "messages": [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
                    {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1}},
                    {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/repo/app"}},
                    {"jsonrpc": "2.0", "id": 2, "result": {"sessionId": "s1"}},
                    {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "plan", "entries": [{"content": "Step", "status": "bogus"}]}}},
                    {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "diff", "path": "/etc/hosts"}}},
                ],
            }
        )
        self.assertFalse(rep.valid)
        codes = {f.code for f in rep.findings}
        self.assertIn("INVALID_PLAN_STATUS", codes)
        self.assertIn("DIFF_PATH_OUT_OF_BOUNDS", codes)
        self.assertIn("DIFF_MISSING_NEW_TEXT", codes)

    def test_malformed_trace_raises_error(self):
        with self.assertRaises(AcpConformanceError):
            validate_acp_trace({"workspace_root": "relative/path", "messages": []})

    def test_cli_demo_and_input_file(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo", "--json"])
        self.assertEqual(rc, 0)
        demo = json.loads(buf.getvalue())
        self.assertTrue(demo["reports"][0]["valid"])
        self.assertFalse(demo["reports"][1]["valid"])

        trace = {
            "workspace_root": "/w",
            "messages": [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
                {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1}},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "acp.json"
            p.write_text(json.dumps(trace), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc2 = main(["--input", str(p), "--json"])
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(out.getvalue())["valid"])


if __name__ == "__main__":
    unittest.main()
