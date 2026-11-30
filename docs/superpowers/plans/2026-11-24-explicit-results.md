# Explicit business result scope repair

Goal: retain source-verified contradictions in already drawn SSD/sequence/activity behavior without requiring missing state-machine internals.

- [x] Add a business_result dimension for behavioral views and prompt guidance separating observable outcome from internal transition completeness. Prompt version 0.7.3.
- [x] Add a narrow compatibility normalization: a state_transition conflict in SSD/sequence/activity may become business_result only with a valid issue, exact requirement/model evidence, covered location and behavioral source syntax. No omission or unsupported-view bypass.
- [x] Add regressions for explicit SSD results, missing transitions, invalid citations and reverse arrows/activity actions. Existing usecase boundary tests remain intact.
- [x] All 100 tests passed. logs/explicit-results-validation-20261124.json records a reconstructed fixture using the saved excluded title and real source (not a raw model replay). No new model calls or changes to original live reports.
