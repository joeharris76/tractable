# Decision records

All decision records live here. Numbers are stable and are cited from commits,
tracker items, and source comments, so records are moved rather than renumbered.

| ADR | Decision |
| --- | --- |
| [0001](0001-audit-open-policy.md) | Audit-on-open policy |
| [0002](0002-hosted-replica-measurement.md) | Hosted replica measurement |
| [0003](0003-claim-coordinated-agent-workflow.md) | Claim-coordinated agent workflow |
| [0004](0004-hosted-credential-lifecycle.md) | Hosted credential lifecycle |
| [0005](0005-hosted-credential-provider.md) | Hosted credential provider |
| [0006](0006-mcp-sole-agent-interface.md) | MCP as the sole agent interface |
| [0007](0007-json-git-tracker.md) | JSON/Git tracker replacing the database runtime |
| [0008](0008-audited-claim-takeover.md) | Audited claim takeover (amends 0003 §2.2) |
| [0009](0009-time-held-readiness.md) | Time-held readiness |
| [0010](0010-deferral-verbs.md) | First-class deferral verbs |
| [0011](0011-git-object-store-cache.md) | Git object store as the local state cache |
| [0012](0012-batch-v2-integration-loop.md) | Batch v2 integration-branch loop (amends 0006 G2, 0007, 0008) |
| [0013](0013-rename-to-tractable.md) | Rename to tractable and release as 1.0.0 (amends 0006 G10) |
| [0014](0014-session-state-fields.md) | Session-state fields: blocked reasons, decisions, acceptance progress, size caps, credential refusal |
| [0015](0015-cache-namespace-url-normalization.md) | Normalize remote URLs in cache namespace hashing (amends 0011) |

0001 through 0003 previously lived in `_project/decisions/`. That directory held
a superseded copy of 0003 alongside the current one in this directory; the
current text was kept and the stale copy removed.
