# Three-view case implementation plan

Goal: create a train booking case with usecase, activity and system sequence diagrams and three independent seeded defects.

Scope: add test-cases/train-three-view-demo only, and update the case index. Preserve previous inputs and actual run evidence. No runtime changes or paid model calls.

- [x] Write requirements with an explicit user-goal modeling acceptance rule; do not assert that login is universally an invalid use case.
- [x] Create the three complete diagrams and an input manifest with no top_k override, no explicit rules and no expected-answer input.
- [x] Keep expected faults and source positions separately in expected.json.
- [x] Verify load_request, prompt-answer separation and default candidate limit. Real LiSSA retrieval returned all 12 positive candidate pairs. No local PlantUML renderer JAR found, rendering not verified.
- [x] Document the real-model run command and mark the case as not yet live-tested.
