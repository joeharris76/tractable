"""Public API for the JSON/Git TODO tracker."""

from importlib.metadata import version

from . import store
from .errors import (
    E_ACTIVE_CLAIMS,
    E_BATCH_HEAD,
    E_BATCH_OWNER,
    E_CLAIM_STALE,
    E_CONFLICT,
    E_CURSOR_STALE,
    E_ITEM_TOO_LARGE,
    E_MULTIPLE_CLAIMS,
    E_NOTHING_READY,
    E_NO_PRINCIPAL,
    E_OFFLINE,
    E_OPEN_DEFERRALS,
    E_OPEN_QUESTIONS,
    E_OUTPUT_TRUNCATED,
    E_OVERSIZED,
    E_SCHEMA,
    E_SECRET,
    E_STATE,
    E_UNKNOWN,
    TractableError,
    TodoError,
)
from .git_backend import ReconcileResult, StateRef, bootstrap, history, mutate, new_op_id, read, reconcile
from .service import TrackerService, count_tokens

TOOL_VERSION = version("tractable")
BATCH_CAPABILITY = store.batch_capability(TOOL_VERSION)

__all__ = [
    "E_ACTIVE_CLAIMS",
    "E_BATCH_HEAD",
    "E_BATCH_OWNER",
    "E_CLAIM_STALE",
    "E_CONFLICT",
    "E_CURSOR_STALE",
    "E_ITEM_TOO_LARGE",
    "E_MULTIPLE_CLAIMS",
    "E_NOTHING_READY",
    "E_NO_PRINCIPAL",
    "E_OFFLINE",
    "E_OPEN_DEFERRALS",
    "E_OPEN_QUESTIONS",
    "E_OUTPUT_TRUNCATED",
    "E_OVERSIZED",
    "E_SCHEMA",
    "E_SECRET",
    "E_STATE",
    "E_UNKNOWN",
    "BATCH_CAPABILITY",
    "TOOL_VERSION",
    "ReconcileResult",
    "StateRef",
    "TractableError",
    "TodoError",
    "TrackerService",
    "bootstrap",
    "count_tokens",
    "history",
    "mutate",
    "new_op_id",
    "read",
    "reconcile",
    "store",
]
