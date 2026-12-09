"""Prepared-member delivery contract tests."""

from __future__ import annotations

import hashlib
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tractable import git_backend, store
from tractable.batch_evidence import changed_paths
from tractable.errors import TodoError
from tractable.service import TrackerService


def _snap() -> store.Snapshot:
    return store.Snapshot(index=store.empty_index(), details={})


def _head(snap: store.Snapshot, batch_id: str = "batch-1") -> str:
    batch = snap.index.get("batches", {}).get(batch_id)
    count = len(batch["integration_log"]) if batch else 0
    return hashlib.sha1(f"integration-head-{count}".encode()).hexdigest()


def _bound_head(snap: store.Snapshot) -> str:
    return snap.index["batches"]["batch-1"]["integration_head"]


def _git_checkout(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "source"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    (repo / "README").write_text("source\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "source"], check=True)
    revision = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    return repo, revision


def _verification(revision: str) -> dict:
    return {
        "status": "passed",
        "revision": revision,
        "clean": True,
        "suite": "bounded-upstream",
        "command": ["uv", "run", "--", "pytest", "tests/test_batch_delivery.py", "-q"],
        "review": {"outcome": "clear"},
    }


def _register(snap: store.Snapshot, revision: str, members: list[str], scope: dict[str, list[str]] | None = None) -> None:
    scope = scope or {member: [f"{member}/**"] for member in members}
    store.op_register_batch(
        snap, batch_id="batch-1", project_id="tractable", repository="repo",
        owner="worker", owner_generation="1" * 32, integration_branch="main",
        integration_worktree="/tmp/integration", start_head=revision,
        members=members, scope=scope, scope_hash=store.scope_digest(scope),
        delivery_boundary="final-pr", terminal_outcome="merged", confirm_schema3_cutover=True,
    )


def _final_evidence(snap: store.Snapshot, revision: str, members: list[str]) -> dict:
    head = _bound_head(snap)
    return {
        "status": "passed", "project_id": "tractable", "repository": "repo",
        "batch_id": "batch-1", "tree_worktree": "/tmp/integration", "tree_revision": head,
        "integration_branch": "main", "integration_head": head,
        "scope_hash": snap.index["batches"]["batch-1"]["scope_hash"],
        "member_heads": {member: revision for member in members},
        "member_ranges": {member: {"base": revision, "head": revision} for member in members},
        "changed_files": [],
        "final_pr": {"repository": "repo", "number": 1, "node_id": "PR_1", "head": head},
        "suite": "combined-tree", "clean": True,
    }


def test_prepare_releases_claim_without_done_and_unlocks_explicit_member(tmp_path: Path) -> None:
    source, revision = _git_checkout(tmp_path)
    snap = _snap()
    _register(snap, revision, ["a", "b"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    store.op_create(
        snap, item_id="b", title="B", needs=["a"],
        batch={"batch_id": "batch-1", "member_id": "b", "implementation_dependencies": ["a"]},
    )
    store.op_create(snap, item_id="c", title="C", needs=["a"])
    claim = store.op_take(snap, "a", "worker")
    receipt = store.op_prepare(
        snap,
        "a",
        "worker",
        claim["claim"]["generation"],
        batch_id="batch-1",
        member_id="a",
        source_worktree=str(source),
        source_revision=revision,
        source_base=revision,
        accepted_head=revision,
        integration_head=_head(snap),
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"],
        verification=_verification(revision),
    )
    assert receipt["status"] == "open"
    assert snap.index["items"]["a"]["status"] == "open"
    assert snap.index["items"]["a"]["claim"] is None
    # The edge is explicitly registered as batch metadata; ordinary needs do
    # not become prepared dependencies by accident.
    store.validate_snapshot(snap.index, snap.details)
    assert store.is_ready("b", snap) is True
    assert store.is_ready("c", snap) is False
    assert snap.index["items"]["a"]["status"] != "done"


def test_prepare_rejects_stale_or_dirty_source_and_bad_evidence(tmp_path: Path) -> None:
    source, revision = _git_checkout(tmp_path)
    assert TrackerService._validate_source_checkout(str(source), revision) == str(source.resolve())
    (source / "dirty").write_text("drift\n", encoding="utf-8")
    with pytest.raises(TodoError):
        TrackerService._validate_source_checkout(str(source), revision)
    (source / "dirty").unlink()
    snap = _snap()
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    claim = store.op_take(snap, "a", "worker")
    with pytest.raises(TodoError):
        store.op_prepare(
            snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
            source_worktree=str(source), source_revision="0" * 40, verification=_verification(revision),
            source_base=revision, accepted_head=revision, integration_head=_head(snap),
            scope_hash=snap.index["batches"]["batch-1"]["scope_hash"],
        )
    with pytest.raises(TodoError):
        store.op_prepare(
            snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
            source_worktree="relative", source_revision=revision, verification=_verification(revision),
            source_base=revision, accepted_head=revision, integration_head=_head(snap),
            scope_hash=snap.index["batches"]["batch-1"]["scope_hash"],
        )


def test_prepare_without_batch_metadata_returns_todo_error() -> None:
    snap = _snap()
    revision = "a" * 40
    store.op_create(snap, item_id="a", title="A")
    claim = store.op_take(snap, "a", "worker")
    with pytest.raises(TodoError) as exc:
        store.op_prepare(
            snap, "a", "worker", claim["claim"]["generation"],
            batch_id="batch-1", member_id="a", source_worktree="/tmp/source",
            source_revision=revision, source_base=revision, accepted_head=revision,
            integration_head=_head(snap), scope_hash="0" * 64,
            verification=_verification(revision),
        )
    assert exc.value.code == "E_STATE"


def test_malformed_final_evidence_returns_todo_error() -> None:
    with pytest.raises(TodoError) as exc:
        store._validate_final_evidence("a", {
            "status": "passed", "project_id": "tractable", "repository": "repo",
            "batch_id": "batch-1", "tree_worktree": "/tmp/integration",
            "tree_revision": "a" * 40, "integration_branch": "main",
            "integration_head": "a" * 40, "scope_hash": "0" * 64,
            "suite": "combined-tree",
        })
    assert exc.value.code == "E_FINAL_EVIDENCE"


def test_prepared_finish_requires_current_final_tree_evidence(tmp_path: Path) -> None:
    source, revision = _git_checkout(tmp_path)
    snap = _snap()
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree=str(source), source_revision=revision, source_base=revision,
        accepted_head=revision, integration_head=_head(snap),
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
    )
    claim = store.op_take(snap, "a", "worker")
    with pytest.raises(TodoError) as exc:
        store.op_finish(snap, "a", "worker", claim["claim"]["generation"])
    assert exc.value.code == "E_FINAL_EVIDENCE"
    evidence = _final_evidence(snap, revision, ["a"])
    evidence["final_pr"]["head"] = _bound_head(snap)
    store.op_bind_batch_pr(snap, "batch-1", "worker", "1" * 32, pr_repository="repo", number=1, node_id="PR_1", head=_bound_head(snap))
    store.op_finish(snap, "a", "worker", claim["claim"]["generation"], evidence)
    assert snap.index["items"]["a"]["status"] == "done"
    assert snap.index["batches"]["batch-1"]["lifecycle"] == "completed"


def test_registered_batch_member_cannot_finish_before_prepare() -> None:
    snap = _snap()
    revision = "f" * 40
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    claim = store.op_take(snap, "a", "worker")
    with pytest.raises(TodoError) as exc:
        store.op_finish(snap, "a", "worker", claim["claim"]["generation"])
    assert exc.value.code == "E_FINAL_EVIDENCE"
    assert snap.index["items"]["a"]["status"] == "active"
    assert snap.index["batches"]["batch-1"]["lifecycle"] == "active"


def test_owner_abort_is_claim_safe_idempotent_and_clears_prepared_work() -> None:
    snap = _snap()
    revision = "e" * 40
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    claim = store.op_take(snap, "a", "worker")
    with pytest.raises(TodoError) as exc:
        store.op_abort_batch(snap, "batch-1", "worker", "1" * 32)
    assert exc.value.code == "E_ACTIVE_CLAIMS"
    store.op_release(snap, "a", "worker", claim["claim"]["generation"])
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree="/tmp/source", source_revision=revision, source_base=revision,
        accepted_head=revision, integration_head=_head(snap),
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
    )
    store.op_bind_batch_pr(snap, "batch-1", "worker", "1" * 32, pr_repository="repo", number=7, node_id="PR_7", head=_bound_head(snap))
    store.op_abort_batch(snap, "batch-1", "worker", "1" * 32)
    assert snap.index["batches"]["batch-1"]["lifecycle"] == "aborted"
    assert snap.index["items"]["a"]["status"] == "open"
    assert "batch" not in snap.details["a"]
    assert "prepared" not in snap.details["a"]
    assert snap.index["batches"]["batch-1"]["accepted_members"] == {}
    assert snap.index["batches"]["batch-1"]["integrated_members"] == {}
    assert snap.index["batches"]["batch-1"]["final_pr"] == {
        "repository": "repo", "number": 7, "node_id": "PR_7", "head": _bound_head(snap),
    }
    ordinary_claim = store.op_take(snap, "a", "worker")
    assert store.op_finish(snap, "a", "worker", ordinary_claim["claim"]["generation"]) == {
        "id": "a", "status": "done",
    }
    assert store.op_abort_batch(snap, "batch-1", "worker", "1" * 32)["idempotent"] is True


def test_abort_batch_reports_only_changed_members() -> None:
    snap = _snap()
    revision = "e" * 40
    _register(snap, revision, ["a", "b", "c", "ghost"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    store.op_create(snap, item_id="b", title="B")
    store.op_create(snap, item_id="c", title="C")
    store.op_update(snap, "c", status="blocked", reason="waiting on a")
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree="/tmp/source", source_revision=revision, source_base=revision,
        accepted_head=revision, integration_head=_head(snap),
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
    )
    out = store.op_abort_batch(snap, "batch-1", "worker", "1" * 32)
    # a lost its receipt, c lost its blocked status; b never changed and
    # the phantom registry member has no task to record on.
    assert out["affected"] == ["a", "c"]
    assert snap.index["items"]["c"]["status"] == "open"
    assert "blocked_reason" not in snap.details["c"]


def _session_service(tmp_path: Path, worker: str = "worker"):
    remote = tmp_path / "batch-attr.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
    ref = git_backend.StateRef(remote=str(remote), branch="todo-state")
    git_backend.bootstrap(ref)
    svc = TrackerService(
        ref=ref, cache_dir=tmp_path / "cache", worker=worker,
        session_id="session-a", client_name="pytest",
    )
    return svc, ref


def _member_kwargs(member_id: str) -> dict:
    return {"batch_id": "batch-1", "member_id": member_id, "implementation_dependencies": []}


def test_service_abort_records_affected_members_only(tmp_path: Path) -> None:
    svc, ref = _session_service(tmp_path)
    revision = "e" * 40

    def seed(snap) -> dict:
        _register(snap, revision, ["a", "b"])
        store.op_create(snap, item_id="a", title="A", batch=_member_kwargs("a"))
        store.op_create(snap, item_id="b", title="B")
        claim = store.op_take(snap, "a", "worker")
        store.op_prepare(
            snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
            source_worktree="/tmp/source", source_revision=revision, source_base=revision,
            accepted_head=revision, integration_head=_head(snap),
            scope_hash=snap.index["batches"]["batch-1"]["scope_hash"],
            verification=_verification(revision),
        )
        return {"id": "seed"}

    assert git_backend.mutate(ref, op="update", summary="seed", worker="seeder", apply=seed).ok
    ack = svc.abort_batch("batch-1", "1" * 32)
    assert ack["ok"], ack
    snap = git_backend.read(ref, tmp_path / "cache").snapshot
    assert [entry["op"] for entry in snap.details["a"]["sessions"]] == ["abort"]
    assert snap.details["a"]["sessions"][0]["session_id"] == "session-a"
    assert "generation" not in snap.details["a"]["sessions"][0]
    assert "sessions" not in snap.details["b"]
    shown = svc.show_item("a")
    assert shown["ok"] and shown["data"]["sessions"]["last"]["op"] == "abort"
    # A repeat abort changes nothing: recording stays silent and the
    # legacy refusal survives.
    again = svc.abort_batch("batch-1", "1" * 32)
    assert not again["ok"]


def test_service_abort_after_expired_claim_shows_abort_last(tmp_path: Path) -> None:
    svc, ref = _session_service(tmp_path)
    revision = "e" * 40
    past = datetime.now(timezone.utc) - timedelta(days=2)

    def seed(snap) -> dict:
        _register(snap, revision, ["m"])
        store.op_create(snap, item_id="m", title="M", batch=_member_kwargs("m"))
        took = store.op_take(snap, "m", "worker", now=past)
        store.record_session(
            snap, "m", actor="worker", session_id="s-old", client=None,
            op="take", op_id="1" * 32, generation=took["claim"]["generation"],
        )
        return {"id": "seed"}

    assert git_backend.mutate(ref, op="update", summary="seed", worker="seeder", apply=seed).ok
    assert svc.abort_batch("batch-1", "1" * 32)["ok"]
    shown = svc.show_item("m")
    assert shown["ok"], shown
    log = git_backend.read(ref, tmp_path / "cache").snapshot.details["m"]["sessions"]
    assert [entry["op"] for entry in log] == ["take", "abort"]
    assert shown["data"]["sessions"]["last"]["op"] == "abort"


def test_service_takeover_by_non_owner_is_reserved_and_never_transfers_ownership(tmp_path: Path) -> None:
    remote = tmp_path / "takeover-batch.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
    ref = git_backend.StateRef(remote=str(remote), branch="todo-state")
    git_backend.bootstrap(ref)
    revision = "e" * 40

    def seed(snap) -> dict:
        scope = {"m": ["m/**"]}
        store.op_register_batch(
            snap, batch_id="batch-1", project_id="tractable", repository="repo",
            owner="victim", owner_generation="2" * 32, integration_branch="main",
            integration_worktree="/tmp/integration", start_head=revision,
            members=["m"], scope=scope, scope_hash=store.scope_digest(scope),
            delivery_boundary="final-pr", terminal_outcome="merged", confirm_schema3_cutover=True,
        )
        store.op_create(snap, item_id="m", title="M", batch=_member_kwargs("m"))
        store.op_take(snap, "m", "victim")
        return {"id": "seed"}

    assert git_backend.mutate(ref, op="update", summary="seed", worker="seeder", apply=seed).ok
    taker = TrackerService(
        ref=ref, cache_dir=tmp_path / "cache", worker="taker", session_id="session-a",
    )
    out = taker.takeover("m", "victim", "owner session exhausted")
    assert not out["ok"] and out["code"] == "E_BATCH_OWNER"
    assert "victim" in out["error"]
    snap = git_backend.read(ref, tmp_path / "cache").snapshot
    assert snap.index["batches"]["batch-1"]["owner"] == "victim"


def test_service_update_records_invalidate_on_dependents(tmp_path: Path) -> None:
    svc, ref = _session_service(tmp_path)
    revision = "b" * 40

    def seed(snap) -> dict:
        _register(snap, revision, ["a", "b"])
        store.op_create(snap, item_id="a", title="A", batch=_member_kwargs("a"))
        store.op_create(
            snap, item_id="b", title="B", needs=["a"],
            batch={"batch_id": "batch-1", "member_id": "b", "implementation_dependencies": ["a"]},
        )
        claim = store.op_take(snap, "b", "worker")
        store.op_prepare(
            snap, "b", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="b",
            source_worktree="/tmp/source", source_revision=revision, source_base=revision,
            accepted_head=revision, integration_head=_head(snap),
            scope_hash=snap.index["batches"]["batch-1"]["scope_hash"],
            verification=_verification(revision), implementation_dependencies=["a"],
        )
        return {"id": "seed"}

    assert git_backend.mutate(ref, op="update", summary="seed", worker="seeder", apply=seed).ok
    assert svc.update_item("a", title="A changed")["ok"]
    snap = git_backend.read(ref, tmp_path / "cache").snapshot
    a_log = snap.details["a"]["sessions"]
    b_log = snap.details["b"]["sessions"]
    assert [entry["op"] for entry in a_log] == ["update"]
    assert [entry["op"] for entry in b_log] == ["invalidate"]
    # One commit links the whole cascade.
    assert b_log[0]["op_id"] == a_log[0]["op_id"]
    assert b_log[0]["session_id"] == "session-a"


def test_abort_expired_active_member_returns_it_to_open() -> None:
    snap = _snap()
    revision = "c" * 40
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    store.op_take(snap, "a", "worker", now=datetime(2020, 1, 1, tzinfo=timezone.utc))
    assert snap.index["items"]["a"]["status"] == "active"
    store.op_abort_batch(snap, "batch-1", "worker", "1" * 32)
    assert snap.index["items"]["a"]["status"] == "open"
    assert snap.index["items"]["a"]["claim"] is None
    assert "batch" not in snap.details["a"]


def test_abort_preserves_dropped_member_state() -> None:
    snap = _snap()
    revision = "b" * 40
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    store.op_drop(snap, "a", reason="no longer needed")
    store.op_abort_batch(snap, "batch-1", "worker", "1" * 32)
    assert snap.index["items"]["a"]["status"] == "dropped"
    assert "batch" not in snap.details["a"]


def test_prepared_member_cannot_be_dropped_while_batch_is_active() -> None:
    snap = _snap()
    revision = "b" * 40
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree="/tmp/source", source_revision=revision, source_base=revision,
        accepted_head=revision, integration_head=_head(snap),
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
    )
    with pytest.raises(TodoError) as exc:
        store.op_drop(snap, "a", reason="no longer needed")
    assert exc.value.code == "E_STATE"
    assert snap.index["items"]["a"]["status"] == "open"
    assert "prepared" in snap.details["a"]


def test_abort_refuses_done_members_without_reopening_them() -> None:
    snap = _snap()
    revision = "d" * 40
    _register(snap, revision, ["a", "b"])
    for item_id in ("a", "b"):
        store.op_create(
            snap, item_id=item_id, title=item_id.upper(),
            batch={"batch_id": "batch-1", "member_id": item_id, "implementation_dependencies": []},
        )
    snap.index["items"]["a"]["status"] = "done"
    with pytest.raises(TodoError) as exc:
        store.op_abort_batch(snap, "batch-1", "worker", "1" * 32)
    assert exc.value.code == "E_STATE"
    assert snap.index["items"]["a"]["status"] == "done"
    assert snap.index["items"]["b"]["status"] == "open"
    assert snap.index["batches"]["batch-1"]["lifecycle"] == "active"


def test_register_failure_restores_legacy_schema_version() -> None:
    snap = _snap()
    snap.index["schema_version"] = 1
    with pytest.raises(TodoError):
        store.op_register_batch(
            snap, batch_id="batch-1", project_id="tractable", repository="repo", owner="worker",
            owner_generation="1" * 32, integration_branch="main", integration_worktree="/tmp/integration",
            start_head="f" * 40, members=["a"], scope={"a": []}, scope_hash="0" * 64,
            delivery_boundary="final-pr", terminal_outcome="merged",
        )
    assert snap.index["schema_version"] == 1


def test_member_edit_invalidates_prepared_receipt() -> None:
    snap = _snap()
    revision = "a" * 40
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree="/tmp/source", source_revision=revision, source_base=revision,
        accepted_head=revision, integration_head=_head(snap),
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
    )
    assert "prepared" in snap.details["a"]
    updated = store.op_update(snap, "a", title="A changed")
    assert "prepared_receipt" in updated["changed"]
    assert "prepared" not in snap.details["a"]


def test_member_edit_invalidates_transitive_downstream_receipts() -> None:
    snap = _snap()
    revision = "b" * 40
    _register(snap, revision, ["a", "b", "c"])
    for item_id, needs, deps in (("a", [], []), ("b", ["a"], ["a"]), ("c", ["b"], ["b"])):
        store.op_create(
            snap, item_id=item_id, title=item_id.upper(), needs=needs,
            batch={"batch_id": "batch-1", "member_id": item_id, "implementation_dependencies": deps},
        )
    for item_id, deps in (("a", []), ("b", ["a"]), ("c", ["b"])):
        claim = store.op_take(snap, item_id, "worker")
        store.op_prepare(
            snap, item_id, "worker", claim["claim"]["generation"], batch_id="batch-1", member_id=item_id,
            source_worktree="/tmp/source", source_revision=revision, source_base=revision,
            accepted_head=revision, integration_head=_head(snap),
            scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
            implementation_dependencies=deps,
        )
    updated = store.op_update(snap, "a", title="A changed")
    assert updated["invalidated"] == ["b", "c"]
    assert all("prepared" not in snap.details[item_id] for item_id in ("a", "b", "c"))


def test_member_edit_cannot_invalidate_completed_dependent() -> None:
    snap = _snap()
    revision = "b" * 40
    _register(snap, revision, ["a", "b"])
    for item_id, needs, deps in (("a", [], []), ("b", ["a"], ["a"])):
        store.op_create(
            snap, item_id=item_id, title=item_id.upper(), needs=needs,
            batch={"batch_id": "batch-1", "member_id": item_id, "implementation_dependencies": deps},
        )
        claim = store.op_take(snap, item_id, "worker")
        store.op_prepare(
            snap, item_id, "worker", claim["claim"]["generation"], batch_id="batch-1", member_id=item_id,
            source_worktree="/tmp/source", source_revision=revision, source_base=revision,
            accepted_head=revision, integration_head=_head(snap),
            scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
            implementation_dependencies=deps,
        )
    store.op_bind_batch_pr(snap, "batch-1", "worker", "1" * 32, pr_repository="repo", number=1, node_id="PR_1", head=_bound_head(snap))
    claim = store.op_take(snap, "b", "worker")
    store.op_finish(snap, "b", "worker", claim["claim"]["generation"], _final_evidence(snap, revision, ["a", "b"]))
    with pytest.raises(TodoError) as exc:
        store.op_update(snap, "a", title="changed")
    assert exc.value.code == "E_STATE"
    assert snap.index["items"]["a"]["title"] == "A"
    assert snap.index["items"]["b"]["status"] == "done"
    assert "prepared" in snap.details["b"]
    assert "final_evidence" in snap.details["b"]


def test_distinct_integrated_heads_keep_multiple_predecessors_ready() -> None:
    snap = _snap()
    base, ahead, bhead, merge_head = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)
    _register(snap, base, ["a", "b", "c"], {"a": ["a/**"], "b": ["b/**"], "c": ["c/**"]})
    for item_id, needs, deps in (("a", [], []), ("b", ["a"], ["a"]), ("c", ["a", "b"], ["a", "b"])):
        store.op_create(
            snap, item_id=item_id, title=item_id.upper(), needs=needs,
            batch={"batch_id": "batch-1", "member_id": item_id, "implementation_dependencies": deps},
        )
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree="/tmp/source", source_revision=ahead, source_base=base,
        accepted_head=ahead, integration_head=ahead, scope_hash=snap.index["batches"]["batch-1"]["scope_hash"],
        changed_files=["a/file"], verification=_verification(ahead),
    )
    claim = store.op_take(snap, "b", "worker")
    store.op_prepare(
        snap, "b", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="b",
        source_worktree="/tmp/source", source_revision=bhead, source_base=ahead,
        accepted_head=bhead, integration_head=merge_head, scope_hash=snap.index["batches"]["batch-1"]["scope_hash"],
        changed_files=["b/file"], verification=_verification(bhead),
        implementation_dependencies=["a"],
    )
    assert store.is_ready("c", snap) is True


def test_schema_one_remains_readable_until_preparation_upgrades_it() -> None:
    snap = _snap()
    store.op_create(snap, item_id="legacy", title="Legacy")
    snap.index["schema_version"] = 1
    store.validate_snapshot(snap.index, snap.details)
    assert snap.index["schema_version"] == 1


def test_duplicate_batch_registration_and_foreign_member_fail_closed() -> None:
    snap = _snap()
    revision = "c" * 40
    _register(snap, revision, ["a"])
    with pytest.raises(TodoError):
        _register(snap, revision, ["a"])
    with pytest.raises(TodoError):
        store.op_create(
            snap, item_id="foreign", title="Foreign",
            batch={"batch_id": "batch-1", "member_id": "z", "implementation_dependencies": []},
        )


def test_active_batch_membership_is_unique_and_immutable() -> None:
    snap = _snap()
    revision = "c" * 40
    _register(snap, revision, ["a"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    with pytest.raises(TodoError) as exc:
        store.op_update(
            snap, "a", batch={"batch_id": "other", "member_id": "a", "implementation_dependencies": []}
        )
    assert exc.value.code == "E_STATE"
    with pytest.raises(TodoError) as exc:
        store.op_register_batch(
            snap, batch_id="batch-2", project_id="tractable", repository="repo", owner="worker",
            owner_generation="2" * 32, integration_branch="main", integration_worktree="/tmp/integration",
            start_head=revision, members=["a"], scope={"a": ["a/**"]},
            scope_hash=store.scope_digest({"a": ["a/**"]}), delivery_boundary="final-pr",
            terminal_outcome="merged",
        )
    assert exc.value.code == "E_CONFLICT"


def test_schema_three_cutover_requires_explicit_confirmation() -> None:
    snap = _snap()
    snap.index = {"schema_version": 1, "items": {}}
    revision = "c" * 40
    with pytest.raises(TodoError) as exc:
        store.op_register_batch(
            snap, batch_id="batch-1", project_id="tractable", repository="repo", owner="worker",
            owner_generation="1" * 32, integration_branch="main", integration_worktree="/tmp/integration",
            start_head=revision, members=["a"], scope={"a": ["a/**"]},
            scope_hash=store.scope_digest({"a": ["a/**"]}), delivery_boundary="final-pr",
            terminal_outcome="merged",
        )
    assert exc.value.code == "E_STATE"
    assert snap.index["schema_version"] == 1
    store.op_register_batch(
        snap, batch_id="batch-1", project_id="tractable", repository="repo", owner="worker",
        owner_generation="1" * 32, integration_branch="main", integration_worktree="/tmp/integration",
        start_head=revision, members=["a"], scope={"a": ["a/**"]},
        scope_hash=store.scope_digest({"a": ["a/**"]}), delivery_boundary="final-pr",
        terminal_outcome="merged", confirm_schema3_cutover=True,
    )
    assert snap.index["schema_version"] == 4


def test_real_git_scope_and_repository_identity_checks(tmp_path: Path) -> None:
    source, base = _git_checkout(tmp_path)
    subprocess.run(["git", "-C", str(source), "remote", "add", "origin", "https://example.invalid/tractable.git"], check=True)
    (source / "a").mkdir()
    (source / "a" / "ok.txt").write_text("ok\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(source), "add", "a/ok.txt"], check=True)
    subprocess.run(["git", "-C", str(source), "commit", "--quiet", "-m", "member"], check=True)
    head = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    assert TrackerService._validate_source_checkout(
        str(source), head, expected_repository="https://example.invalid/tractable.git"
    ) == str(source.resolve())
    with pytest.raises(TodoError):
        TrackerService._validate_source_checkout(str(source), head, expected_repository="https://example.invalid/other.git")
    assert changed_paths(source, base, head) == {"a/ok.txt"}


def test_literal_git_paths_are_listed_verbatim(tmp_path: Path) -> None:
    source, base = _git_checkout(tmp_path)
    magic_name = ":(exclude)*"
    (source / magic_name).write_text("accepted\n", encoding="utf-8")
    subprocess.run(["git", "--literal-pathspecs", "-C", str(source), "add", "--", magic_name], check=True)
    subprocess.run(["git", "-C", str(source), "commit", "--quiet", "-m", "accepted"], check=True)
    accepted = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    assert magic_name in changed_paths(source, base, accepted)


def test_dependent_prepare_rejects_caller_selected_empty_range() -> None:
    snap = _snap()
    base, predecessor, accepted = "a" * 40, "b" * 40, "c" * 40
    _register(snap, base, ["a", "b"])
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    store.op_create(
        snap, item_id="b", title="B", needs=["a"],
        batch={"batch_id": "batch-1", "member_id": "b", "implementation_dependencies": ["a"]},
    )
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree="/tmp/source", source_revision=predecessor, source_base=base,
        accepted_head=predecessor, integration_head=predecessor,
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(predecessor),
    )
    claim = store.op_take(snap, "b", "worker")
    with pytest.raises(TodoError) as exc:
        store.op_prepare(
            snap, "b", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="b",
            source_worktree="/tmp/source", source_revision=accepted, source_base=accepted,
            accepted_head=accepted, integration_head=accepted,
            scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(accepted),
            implementation_dependencies=["a"],
        )
    assert exc.value.code == "E_BATCH_HEAD"


def test_runtime_readiness_fails_closed_when_integration_checkout_moves(tmp_path: Path) -> None:
    source, revision = _git_checkout(tmp_path)
    snap = _snap()
    _register(snap, revision, ["a", "b"], {"a": ["a/**"], "b": ["b/**"]})
    snap.index["batches"]["batch-1"]["integration_worktree"] = str(source)
    snap.index["batches"]["batch-1"]["repository"] = str(source)
    store.op_create(
        snap, item_id="a", title="A",
        batch={"batch_id": "batch-1", "member_id": "a", "implementation_dependencies": []},
    )
    store.op_create(
        snap, item_id="b", title="B", needs=["a"],
        batch={"batch_id": "batch-1", "member_id": "b", "implementation_dependencies": ["a"]},
    )
    (source / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(source), "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(source), "commit", "--quiet", "-m", "land a"], check=True)
    landed = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(
        snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
        source_worktree=str(source), source_revision=revision, source_base=revision,
        accepted_head=revision, integration_head=landed,
        scope_hash=snap.index["batches"]["batch-1"]["scope_hash"], verification=_verification(revision),
    )
    service = TrackerService(ref=None, cache_dir=tmp_path, worker="worker")  # type: ignore[arg-type]
    assert service._batch_runtime_ready(snap, "b") is True
    moved = tmp_path / "moved"
    source.rename(moved)
    assert service._batch_runtime_ready(snap, "b") is False


def test_real_git_merge_head_keeps_cumulative_prepared_readiness(tmp_path: Path) -> None:
    repo, base = _git_checkout(tmp_path)
    def run(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    run("checkout", "-b", "worker-a")
    (repo / "a").mkdir()
    (repo / "a" / "file").write_text("A\n", encoding="utf-8")
    run("add", "a/file")
    run("commit", "--quiet", "-m", "A")
    ahead = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    run("checkout", "main")
    (repo / "integration").write_text("I\n", encoding="utf-8")
    run("add", "integration")
    run("commit", "--quiet", "-m", "integration base")
    run("merge", "--no-ff", "worker-a", "-m", "merge A")
    merge_a = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    run("checkout", "-b", "worker-b")
    (repo / "b").mkdir()
    (repo / "b" / "file").write_text("B\n", encoding="utf-8")
    run("add", "b/file")
    run("commit", "--quiet", "-m", "B")
    bhead = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    run("checkout", "main")
    (repo / "integration2").write_text("I2\n", encoding="utf-8")
    run("add", "integration2")
    run("commit", "--quiet", "-m", "integration second")
    run("merge", "--no-ff", "worker-b", "-m", "merge B")
    merge_b = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

    snap = _snap()
    _register(snap, base, ["a", "b", "c"], {"a": ["a/**"], "b": ["b/**"], "c": ["c/**"]})
    batch = snap.index["batches"]["batch-1"]
    batch["integration_worktree"] = str(repo)
    batch["repository"] = str(repo)
    for item_id, needs, deps in (("a", [], []), ("b", ["a"], ["a"]), ("c", ["a", "b"], ["a", "b"])):
        store.op_create(snap, item_id=item_id, title=item_id.upper(), needs=needs,
                        batch={"batch_id": "batch-1", "member_id": item_id, "implementation_dependencies": deps})
    claim = store.op_take(snap, "a", "worker")
    store.op_prepare(snap, "a", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="a",
                     source_worktree=str(repo), source_revision=ahead, source_base=base,
                     accepted_head=ahead, integration_head=merge_a, scope_hash=batch["scope_hash"],
                     changed_files=["a/file"], verification=_verification(ahead))
    claim = store.op_take(snap, "b", "worker")
    store.op_prepare(snap, "b", "worker", claim["claim"]["generation"], batch_id="batch-1", member_id="b",
                     source_worktree=str(repo), source_revision=bhead, source_base=merge_a,
                     accepted_head=bhead, integration_head=merge_b, scope_hash=batch["scope_hash"],
                     changed_files=["b/file"], verification=_verification(bhead), implementation_dependencies=["a"])
    service = TrackerService(ref=None, cache_dir=tmp_path, worker="worker")  # type: ignore[arg-type]
    assert store.is_ready("c", snap) is True
    assert service._batch_runtime_ready(snap, "c") is True

    run("checkout", "main")
    (repo / "a" / "file").write_text("rewritten\n", encoding="utf-8")
    run("add", "a/file")
    run("commit", "--quiet", "-m", "rewrite A")
    assert service._batch_runtime_ready(snap, "c") is False
