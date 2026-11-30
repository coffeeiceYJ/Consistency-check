# Result validation fixes

**Goal:** Fix the two reported validation defects without treating incomplete or unsupported conclusions as successful checks.
**Architecture:** Validate source evidence after unioning legitimate merged findings. Treat an absence claim as a scoped search result rather than demanding a nonexistent source location. Keep positive/contradictory claims strictly source-backed. Keep original reports unchanged.
**Scope:** User requested repair of duplicate-merge validation, missing-expression evidence handling, and user-facing report reliability. No routing redesign or benchmark-specific prompts.

- [x] Add failing regressions for legitimate cross-requirement merges, circular/invalid targets, missing evidence, evidence-free absence, scope exclusions and real saved responses.
- [x] Fix `task_pipeline.resolve_findings`, preserving source/checkpoint lineage and merge-decision evidence.
- [x] Fix `task_data.parse_task_result` absence contract; add program-recorded searched models and source ranges; require unknown consistency for no coverage.
- [x] Clarify general CHECK/RESOLVE prompts: no invented omission location, no merging a false requirement attribution into a valid issue.
- [x] Verify all regressions and actual debug exports, and replay saved responses as offline regression only.
- [x] Run fresh live classified and all routes into new output directories; manually inspect final state, located faults, omissions, duplicates, attribution and exports.
- [x] Document remaining semantic or cost limits honestly; do not publish to GitHub unless requested.

Outcome: 134 tests passed. Fresh all route completed (3 calls), classified route partial from one transport_error (154 calls), no old merge/absence validation failures. Both reports exported directly. All seven located root faults found; TR-005 mapping and absence scope limitations documented. Old reports unchanged.
