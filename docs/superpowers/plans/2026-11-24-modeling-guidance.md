# Modeling guidance update plan

Goal: complete essential, terse, black-box and actor-goal guidance without turning advice into invented business requirements.

Scope: update prompts.py and prompt_profiles.py, document actual behavior in THEORY-PROMPTS.md. No new schema, retrieval policy or live API calls. Execute in the authorized session.

- [x] Extend usecase and SSD profiles with goal discovery, writing guidance and scoped examples.
- [x] Distinguish explicit model acceptance constraints from optional advice; do not prohibit login universally.
- [x] Require checkpoints only for obligations actually present in the input, and reinforce path/termination interpretation.
- [x] Bump prompt version and include profile content in prompt provenance hash.
- [x] Run existing regressions and inspect generated payload for the three-view case; do not claim semantic accuracy improvement from regression success.
