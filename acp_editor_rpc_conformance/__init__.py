"""Agent Client Protocol (ACP) JSON-RPC handshake, update, and FS bounds validator."""
from .core import (
    VALID_PLAN_STATUSES,
    VALID_UPDATE_TYPES,
    AcpConformanceError,
    AcpConformanceFinding,
    AcpConformanceReport,
    is_path_within_workspace,
    validate_acp_trace,
)

__version__ = "0.1.0"
__all__ = [
    "VALID_PLAN_STATUSES",
    "VALID_UPDATE_TYPES",
    "AcpConformanceError",
    "AcpConformanceFinding",
    "AcpConformanceReport",
    "is_path_within_workspace",
    "validate_acp_trace",
]
