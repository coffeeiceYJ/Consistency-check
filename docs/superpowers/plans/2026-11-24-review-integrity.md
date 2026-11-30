# Review integrity repair plan

Goal: prevent a rejected replacement from erasing valid findings and consolidate explicitly shared-origin review variants safely.

Scope: issues.py, prompts.py, issue regression tests and a separate offline reprocessing receipt. Preserve original live report and its partial status; do not claim a model rerun.

- [x] Add failing regressions for ambiguous dismissals, missing merge targets, accepted merges and corrected duplicate reviews. Four new regressions failed before repair.
- [x] Require explicit false_positive or merge disposition; only accepted same-diagram replacement with complete source provenance may consume merged origins.
- [x] Consolidate same-origin review variants without merging unrelated or cross-diagram findings; preserve variant/source IDs for auditing.
- [x] Clarify review task and requirement evidence boundaries in prompts, version 0.7.2.
- [x] Run all 95 regressions successfully. Saved-run offline audit in logs/review-integrity-replay-20261124 preserves all three historical usecase findings as pending; source unchanged, zero new model calls. Seven retained entries are not seven independent faults, and historical semantic duplication is not claimed resolved.
