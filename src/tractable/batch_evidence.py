"""Git file accounting for final batch evidence."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .errors import E_FINAL_EVIDENCE, E_STATE, TodoError


def changed_paths(worktree: str | Path, base: str, head: str) -> set[str]:
    """List literal changed paths between two Git revisions, without rename detection."""
    try:
        output = subprocess.run(
            ["git", "diff", "--no-renames", "--name-only", "-z", f"{base}..{head}", "--"],
            cwd=worktree, check=True, capture_output=True, timeout=30,
        ).stdout
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise TodoError(f"cannot inspect Git diff {base}..{head}: {exc}", code=E_STATE) from exc
    return {os.fsdecode(value) for value in output.split(b"\0") if value}


def develop_exclusions(
    worktree: str | Path,
    head: str,
    integration_log: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
) -> set[str]:
    """Find scope exemptions using the batch's verified log and prepared receipts.

    Only paths matching the last recorded develop parent can be exempt. A
    member or leader fix touching the path keeps it subject to scope.
    """
    candidates: set[str] = set()
    fixes: set[str] = set()
    latest = None
    for entry in integration_log:
        if entry["kind"] == "develop-merge":
            candidates.update(entry["changed_files"])
            latest = entry
        elif entry["kind"] == "fix":
            fixes.update(entry["changed_files"])
    if latest is None:
        return candidates
    candidates.difference_update(fixes)
    for receipt in receipts:
        candidates.difference_update(receipt["changed_files"])
    if candidates:
        try:
            candidates.difference_update(changed_paths(worktree, latest["merged_parent"], head))
        except TodoError as exc:
            raise TodoError(
                f"cannot compare final tree with develop merge {latest['head']}: {exc}", code=E_FINAL_EVIDENCE,
            ) from exc
    return candidates


def final_changed_files(
    worktree: str | Path,
    start_head: str,
    head: str,
    integration_log: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
) -> set[str]:
    """Return the changed paths subject to the frozen batch scope."""
    actual = changed_paths(worktree, start_head, head)
    actual.difference_update(develop_exclusions(worktree, head, integration_log, receipts))
    return actual
