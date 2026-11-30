# Task-based checking implementation plan

Goal: replace mandatory repeated full scans with stable requirement checkpoints, genuine relation classification, bounded task checking and targeted follow-up. Execute natively in the authorized session; no extra execution approval or agents.

Architecture: keep Artifact/CheckRequest and injected Retriever/ModelClient; add checkpoint preparation, a metered stage runner/cache, a native LiSSA classifier adapter, task planning/validation and an orchestrator. Whole diagrams remain the unit; oversized or unresolved scopes are reported, never silently truncated. The current candidate_first/full_context implementations remain explicit legacy comparisons.

Files:
- task_prompts.py: general preparation, relation, main-check and targeted-resolution prompts; no case answers.
- task_data.py: stable checkpoints, source-reference hydration and task result contracts.
- stage_runner.py: budgets, per-stage usage, validated disk cache and cancellation.
- relation_classifier.py + bridge/LissaClassifierBridge.java: native SimpleClassifier via loopback gateway into the injected metered client; related/unrelated/uncertain decisions.
- task_pipeline.py: two-way candidate retrieval, classification, bounded task grouping, optional expansion/review and honest scope/status aggregation.
- pipeline.py/cli.py/reporting modules: route new strategy, compact default user report with separate modeling advice and opt-in debug artifacts.
- tests/test_task_architecture.py: meaningful integration contracts and failure recovery.
- test-cases/train-three-view-demo: remove MR-001, keep three business requirements and two business faults; quality observation is not a mandatory business conflict.

Constraints:
- No forced sparse top_k; default candidate budget covers all current three diagrams. Candidate scores are not classified links.
- Conflict remains related. Uncertainty/failed relation classification is retained for checking and disclosed.
- No permanent all-model reverse audit or second holistic pass in the new strategy.
- Model supplies source references, program extracts quotes; reference validity is not semantic proof.
- No silently dropped valid findings, no arbitrary title-similarity deduplication, no business rules invented from guidance.
- Cache keys include source content/IDs/locations, prompts, provider/model configuration and stage; no keys stored.
- No live credential in source, manifests, cache or reports. Original reports unchanged.
- Only actual live runs support live-result claims. Baseline and routed comparison use identical inputs and account for all stages; no generalized accuracy/cost claim from one case.

Work:
- [x] Add data/runner/adapter tests first, verify failures, then implement modules.
- [x] Prove real upstream classifier invocation with a local fixture transport; expose backend and cache usage.
- [x] Implement task orchestration with bounded contexts, partial per-item validation, pending states and separate advice.
- [x] Update default live entry point while keeping legacy tests explicit; test all old regressions and new failure cases.
- [x] Correct the case without embedding the intended modeling answer in inputs; archive prior case snapshot locally.
- [x] Run authentic routed and all-material baseline checks; evaluate independent business faults, quality suggestions, duplication, failures and full token costs.
- [x] Document implemented workflow, methods, real outcomes and remaining limits; do not publish new code until requested.

Evidence-driven revisions: compact inputs now bypass classification under auto because the measured classification path cost more. Added source-derived activity paths after a false failure-branch verdict, compatible duplicate-row aggregation after a real schema failure, and a usecase-only scope case. Authentic final reports and all iterations are grouped under outputs/task-architecture-20261124; validation details are in docs/VALIDATION-20261124.md. Replay is labeled separately from live runs.
