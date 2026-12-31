"""Core ACP JSON-RPC session handshake, session/update, and fs path boundary validators."""
import posixpath
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set


VALID_UPDATE_TYPES: Set[str] = {
    "agent_message_chunk",
    "agent_thought_chunk",
    "user_message_chunk",
    "tool_call",
    "tool_call_update",
    "plan",
    "diff",
    "available_commands_update",
    "current_mode_update",
}
VALID_PLAN_STATUSES: Set[str] = {"pending", "in_progress", "completed"}
FS_METHODS: Set[str] = {"fs/read_text_file", "fs/write_text_file"}


class AcpConformanceError(ValueError):
    """Raised when an ACP trace payload is structurally invalid."""


@dataclass(frozen=True)
class AcpConformanceFinding:
    """Single protocol or path-boundary finding in an ACP JSON-RPC trace."""

    code: str
    severity: str
    message_index: int
    method: str
    message: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message_index": self.message_index,
            "method": self.method,
            "message": self.message,
        }


@dataclass(frozen=True)
class AcpConformanceReport:
    """Aggregated ACP session trace conformance report."""

    valid: bool
    initialized: bool
    active_session_ids: List[str]
    message_count: int
    update_count: int
    fs_call_count: int
    findings: List[AcpConformanceFinding] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "initialized": self.initialized,
            "active_session_ids": list(self.active_session_ids),
            "message_count": self.message_count,
            "update_count": self.update_count,
            "fs_call_count": self.fs_call_count,
            "findings": [f.to_dict() for f in self.findings],
        }


def _normalize_posix(path: str) -> str:
    cleaned = path.replace("\\", "/").strip()
    return posixpath.normpath(cleaned)


def is_path_within_workspace(workspace_root: str, target_path: str) -> bool:
    """Check whether target_path resolves strictly inside workspace_root."""
    if not workspace_root or not target_path:
        return False
    root_norm = _normalize_posix(workspace_root)
    if not root_norm.startswith("/"):
        return False
    target_norm_raw = target_path.replace("\\", "/").strip()
    if not target_norm_raw.startswith("/"):
        resolved = posixpath.normpath(posixpath.join(root_norm, target_norm_raw))
    else:
        resolved = posixpath.normpath(target_norm_raw)
    if resolved == root_norm:
        return True
    prefix = root_norm if root_norm.endswith("/") else root_norm + "/"
    return resolved.startswith(prefix)


def validate_acp_trace(payload: Dict[str, Any]) -> AcpConformanceReport:
    """Validate an ACP JSON-RPC 2.0 session trace for ordering, chunks, and FS path safety."""
    if not isinstance(payload, dict):
        raise AcpConformanceError("ACP trace payload must be a JSON object")

    workspace_root = str(payload.get("workspace_root", "")).strip()
    if not workspace_root or not workspace_root.replace("\\", "/").startswith("/"):
        raise AcpConformanceError("workspace_root must be a non-empty absolute path")

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        raise AcpConformanceError("messages must be a non-empty list")

    findings: List[AcpConformanceFinding] = []
    pending_requests: Dict[Any, str] = {}
    initialized_req_seen = False
    initialized = False
    active_sessions: List[str] = []
    active_session_set: Set[str] = set()
    update_count = 0
    fs_call_count = 0

    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            raise AcpConformanceError(f"messages[{idx}] must be a JSON object")

        if msg.get("jsonrpc") != "2.0":
            findings.append(
                AcpConformanceFinding("INVALID_JSONRPC_VERSION", "error", idx, str(msg.get("method", "")), "jsonrpc must equal '2.0'")
            )

        if "method" in msg:
            method = str(msg.get("method", "")).strip()
            params = msg.get("params")
            if params is not None and not isinstance(params, dict):
                findings.append(
                    AcpConformanceFinding("INVALID_PARAMS_TYPE", "error", idx, method, "JSON-RPC params must be an object")
                )
                params = {}
            params = params or {}
            msg_id = msg.get("id")
            if msg_id is not None:
                pending_requests[msg_id] = method

            if method == "initialize":
                initialized_req_seen = True
                proto_ver = params.get("protocolVersion")
                if isinstance(proto_ver, bool) or not isinstance(proto_ver, int) or proto_ver < 1:
                    findings.append(
                        AcpConformanceFinding("INVALID_PROTOCOL_VERSION", "error", idx, method, "initialize.protocolVersion must be a positive integer")
                    )
                caps = params.get("clientCapabilities")
                if not isinstance(caps, dict):
                    findings.append(
                        AcpConformanceFinding("MISSING_CLIENT_CAPABILITIES", "error", idx, method, "initialize requires clientCapabilities object")
                    )

            elif method == "session/new":
                if not initialized:
                    findings.append(
                        AcpConformanceFinding(
                            "SESSION_NEW_BEFORE_INITIALIZE",
                            "error",
                            idx,
                            method,
                            "session/new invoked before initialize handshake completed",
                        )
                    )
                cwd = str(params.get("cwd", "")).strip()
                if not cwd or not is_path_within_workspace(workspace_root, cwd):
                    findings.append(
                        AcpConformanceFinding(
                            "SESSION_CWD_OUT_OF_BOUNDS",
                            "error",
                            idx,
                            method,
                            f"session/new cwd '{cwd}' escapes workspace_root '{workspace_root}'",
                        )
                    )
                if "mcpServers" in params and not isinstance(params.get("mcpServers"), list):
                    findings.append(
                        AcpConformanceFinding("INVALID_MCP_SERVERS_LIST", "error", idx, method, "session/new mcpServers must be a list")
                    )

            elif method == "session/prompt":
                sid = str(params.get("sessionId", "")).strip()
                if not sid or sid not in active_session_set:
                    findings.append(
                        AcpConformanceFinding(
                            "UNKNOWN_SESSION_ID",
                            "error",
                            idx,
                            method,
                            f"session/prompt references inactive or unknown sessionId '{sid}'",
                        )
                    )
                prompt = params.get("prompt")
                if not isinstance(prompt, list) or not prompt:
                    findings.append(
                        AcpConformanceFinding("EMPTY_OR_INVALID_PROMPT", "error", idx, method, "session/prompt requires non-empty prompt content list")
                    )

            elif method == "session/update":
                update_count += 1
                sid = str(params.get("sessionId", "")).strip()
                if not sid or sid not in active_session_set:
                    findings.append(
                        AcpConformanceFinding(
                            "UPDATE_UNKNOWN_SESSION",
                            "error",
                            idx,
                            method,
                            f"session/update references unknown sessionId '{sid}'",
                        )
                    )
                update = params.get("update")
                if not isinstance(update, dict):
                    findings.append(
                        AcpConformanceFinding("INVALID_UPDATE_OBJECT", "error", idx, method, "session/update params.update must be an object")
                    )
                else:
                    kind = str(update.get("sessionUpdate", "")).strip()
                    if kind not in VALID_UPDATE_TYPES:
                        findings.append(
                            AcpConformanceFinding(
                                "UNSUPPORTED_SESSION_UPDATE_KIND",
                                "error",
                                idx,
                                method,
                                f"Unsupported sessionUpdate '{kind}'",
                            )
                        )
                    elif kind == "plan":
                        entries = update.get("entries")
                        if not isinstance(entries, list) or not entries:
                            findings.append(
                                AcpConformanceFinding("INVALID_PLAN_ENTRIES", "error", idx, method, "plan update requires non-empty entries list")
                            )
                        else:
                            for e_idx, entry in enumerate(entries):
                                if not isinstance(entry, dict) or not str(entry.get("content", "")).strip():
                                    findings.append(
                                        AcpConformanceFinding("INVALID_PLAN_ENTRY", "error", idx, method, f"plan entry {e_idx} missing content")
                                    )
                                elif entry.get("status") not in VALID_PLAN_STATUSES:
                                    findings.append(
                                        AcpConformanceFinding(
                                            "INVALID_PLAN_STATUS",
                                            "error",
                                            idx,
                                            method,
                                            f"plan entry {e_idx} has invalid status '{entry.get('status')}'",
                                        )
                                    )
                    elif kind == "diff":
                        diff_path = str(update.get("path", "")).strip()
                        if not diff_path or not is_path_within_workspace(workspace_root, diff_path):
                            findings.append(
                                AcpConformanceFinding(
                                    "DIFF_PATH_OUT_OF_BOUNDS",
                                    "error",
                                    idx,
                                    method,
                                    f"diff chunk path '{diff_path}' is missing or outside workspace_root",
                                )
                            )
                        if "newText" not in update:
                            findings.append(
                                AcpConformanceFinding("DIFF_MISSING_NEW_TEXT", "error", idx, method, "diff chunk must include newText")
                            )

            elif method in FS_METHODS:
                fs_call_count += 1
                sid = str(params.get("sessionId", "")).strip()
                if not sid or sid not in active_session_set:
                    findings.append(
                        AcpConformanceFinding("FS_UNKNOWN_SESSION", "error", idx, method, f"{method} references unknown sessionId '{sid}'")
                    )
                target = str(params.get("path", "")).strip()
                if not target or not is_path_within_workspace(workspace_root, target):
                    findings.append(
                        AcpConformanceFinding(
                            "FS_PATH_TRAVERSAL_OUT_OF_BOUNDS",
                            "error",
                            idx,
                            method,
                            f"{method} path '{target}' escapes workspace_root '{workspace_root}'",
                        )
                    )
                if method == "fs/read_text_file":
                    line = params.get("line")
                    limit = params.get("limit")
                    if line is not None and (isinstance(line, bool) or not isinstance(line, int) or line < 1):
                        findings.append(
                            AcpConformanceFinding("INVALID_READ_LINE", "error", idx, method, "fs/read_text_file line must be an integer >= 1")
                        )
                    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0):
                        findings.append(
                            AcpConformanceFinding("INVALID_READ_LIMIT", "error", idx, method, "fs/read_text_file limit must be an integer > 0")
                        )

        elif "result" in msg or "error" in msg:
            msg_id = msg.get("id")
            req_method = pending_requests.pop(msg_id, "")
            if not req_method:
                findings.append(
                    AcpConformanceFinding("UNMATCHED_RPC_RESPONSE", "warning", idx, "", f"Response id={msg_id!r} has no matching request")
                )
                continue
            if "error" in msg:
                continue
            result = msg.get("result")
            if not isinstance(result, dict):
                findings.append(
                    AcpConformanceFinding("INVALID_RESULT_OBJECT", "error", idx, req_method, f"{req_method} result must be an object")
                )
                continue
            if req_method == "initialize" and initialized_req_seen:
                initialized = True
            elif req_method == "session/new":
                sid = str(result.get("sessionId", "")).strip()
                if not sid:
                    findings.append(
                        AcpConformanceFinding("MISSING_SESSION_ID", "error", idx, req_method, "session/new result missing sessionId")
                    )
                elif sid not in active_session_set:
                    active_session_set.add(sid)
                    active_sessions.append(sid)
        else:
            findings.append(
                AcpConformanceFinding("MALFORMED_JSONRPC_FRAME", "error", idx, "", "Frame must contain method, result, or error")
            )

    has_error = any(f.severity == "error" for f in findings)
    return AcpConformanceReport(
        valid=not has_error,
        initialized=initialized,
        active_session_ids=active_sessions,
        message_count=len(messages),
        update_count=update_count,
        fs_call_count=fs_call_count,
        findings=findings,
    )
