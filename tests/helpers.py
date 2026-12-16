from copy import deepcopy
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from consistency_check.workflow import load_manifest


def fixture(variant="good"):
    return load_manifest(ROOT / "examples" / "meeting-room" / variant / "case.json")


def obligation_decision(projection_id, result, reasoning, *, witnesses=(), confidence=.95, **fields):
    difference, violation = {
        'Consistent': ('Same', 'No'),
        'Conflict': ('Different', 'Yes'),
        'Missing': ('Different', 'Yes'),
        'Uncertain': ('Unknown', 'Unknown'),
    }[result]
    evidence = {'Conflict': 'ExplicitContradiction', 'Missing': 'AbsentInInventory',
                'Consistent': 'Demonstrated', 'Uncertain': 'Ambiguous'}[result]
    return dict(projection_id=projection_id, requirement_summary='Required facet',
        model_finding=reasoning, witness_element_ids=list(witnesses), trigger_element_ids=[],
        difference=difference, violates_requirement=violation, reasoning=reasoning,
        result=result, confidence=confidence, evidence_assessment=evidence) | fields


class QueueClient:
    """A labeled test double for transport/contract tests, never a real LLM."""
    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, system, payload):
        self.requests.append((system, deepcopy(payload)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return deepcopy(answer)
