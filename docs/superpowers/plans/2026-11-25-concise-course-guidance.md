# Concise course guidance update

**Goal:** Make class association reading and repair suggestions explicit, using the user's three course notes without adding business rules.
**Scope:** prompt_profiles.py, the shared CHECK repair instruction, prompt version and theory-source documentation. No new parser, schema, routing or benchmark-specific rules.

- [x] Read relevant text in Lec03-05, Lec06 and Lec07; distinguish course conventions from semantic rules.
- [x] Replace vague multiplicity advice with endpoint formulas, interval meanings, independent bidirectional obligations and repair read-back.
- [x] Clarify use-case relation direction/goal scope and SSD pre/postconditions only where existing rules are insufficient.
- [x] Keep sources, selection rationale and any operational interpretations traceable in THEORY-PROMPTS.md; do not modify the original notes.
- [x] Run existing regression tests and inspect actual task payloads for guide propagation. Do not claim model correctness from prompt text or unit tests.

Result: profile injection checked; 134 existing regressions passed. A one-call live transfer probe returned correct association snippets and bidirectional interpretations for Employee/Department and Project/Member. This is not an end-to-end benchmark or general correctness proof. No GitHub push performed.
