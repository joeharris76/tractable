# ADR 0015: Normalize Remote URLs in Cache Namespace Hashing

- **Status**: Accepted
- **Date**: 2026-12-09
- **Amends**: ADR 0011 (Git object store as the local state cache): namespace hashing

## Context

`namespace(ref)` hashed `ref.remote + "\0" + ref.branch` verbatim. Equivalent
spellings of the same remote—with or without `.git`, with a trailing slash,
with different host casing, or across HTTPS and SSH (`https://github.com/owner/repo`
vs `git@github.com:owner/repo.git`)—hashed to different namespaces and duplicated
the entire local object store on disk.

## Decision

Normalize network remote spellings before hashing in `git_backend.normalize_remote`:

- Network URLs (`http`, `https`, `ssh`, `git`) and scp-like remotes
  (`[user@]host:path`) normalize to `host[:nondefault-port]/path`: userinfo and
  default ports (`443`, `80`, `22`, `9418`) are dropped, the host is lowercased,
  and leading/trailing slashes and a trailing `.git` suffix are stripped.
- Non-default ports remain in the key so distinct services on the same host do
  not collide.
- Local filesystem paths and `file://` URLs keep their `.git` suffix so distinct
  local directories (such as a worktree `repo` and bare `repo.git`) never share
  a store.

### Migration path

- **Offline reads stay unbroken:** `_offline_cached` and `cached_revision` check
  the normalized namespace first, then fall back to pre-normalization candidate
  namespaces (raw remote spelling and equivalent HTTPS/SSH spellings) until the
  normalized store has a tip.
- **Zero-copy adoption on first open:** When the normalized store does not exist
  yet, `_open_store` locks the normalized namespace, tries a non-blocking
  exclusive lock on the most recently used legacy store with a tip, and renames
  its `store.git` into the normalized namespace.
- **Duplicate cleanup:** `tractable cache prune` treats all pre-normalization
  spellings for the configured remote as aliases of the normalized namespace and
  removes superseded alias namespaces once the normalized store has a tip.

## Rejected alternatives

- **Keeping HTTPS and SSH in separate namespaces.** Rejected: clones of the same
  repository across HTTPS and SSH share the same Git object graph and state
  branch; unifying them eliminates duplicate caches across tools and worktrees.
- **Stripping `.git` from local filesystem paths.** Rejected: `/path/repo` and
  `/path/repo.git` can be distinct local repositories.
