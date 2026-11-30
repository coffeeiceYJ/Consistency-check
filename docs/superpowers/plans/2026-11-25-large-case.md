# Larger train booking test execution plan

> Execute natively in the current session. User authorized constructing and running the test; no additional approval gate.

**Goal:** Create a coherent larger case and assess current published architecture with a fresh real-model run.
**Architecture:** Separate input requirements/models from evaluator ground truth. Use unchanged task_based/auto routing and default candidate limits. Preserve raw machine reports and analyze separately.
**Tech Stack:** Python, PlantUML, Java21/LiSSA, existing DeepSeek HTTPS client.
**Spec:** User request: ????????????? ???.

## Global Constraints
- Do not change checker code/prompts to fit this test.
- Never send expected.json or credentials in model task text.
- Distinguish execution success, found faults, omissions, incorrect findings and partial conclusions.

## Review Focus
- Multi-requirement effects of one root fault: F02 deduplicated.
- Correct parallel evidence must not erase faulty diagrams.
- Class multiplicity read at correct association end.
- Unsupported structure disclosed, graph source not truncated.
- Missing model content must not imply proven implementation absence.

### Task 1: Build inputs and independent oracle
- [x] Write 12 requirements and 12 diagrams spanning six types.
- [x] Record 7 located faults and 1 unexpressed requirement, mandatory relations and correct controls separately.
- [x] Validate loading, PlantUML syntax if renderer available, default auto routing and LiSSA tools.

### Task 2: Execute unchanged checker
- [x] Run fresh live model, no-cache, debug and CSV enabled; budget 220 calls, max output 12000, thinking disabled.
- [x] Preserve progress and input hashes. Never rewrite generated report.md/report.json.

### Task 3: Evaluate and disclose
- [x] Match every expected fault by graph, requirement and actual semantics; distinguish weak/wrong associations.
- [x] Review all extra findings, scope decisions and execution failures.
- [x] Record candidate classification counts, measured calls/tokens, elapsed time; do not infer savings without baseline.

## Execution findings

Both live runs ended partial; 7/7 located root faults detected. Auto:159 calls/278807 tokens. All:4 calls/53125 tokens. Missing-expression and merge-validation limitations documented in the case evaluation/RESULTS.md. Debug comparison export incompatibility fixed with a regression test; 125 tests passed. Original saved JSON unchanged, reports programmatically re-exported. No checking prompt or semantic algorithm changed.
