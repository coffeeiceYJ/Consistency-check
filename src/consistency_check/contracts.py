"""Small strict JSON-Schema validator and shared contracts (standard library only).

Only keywords used in this module are supported. Unknown schema keywords fail,
so callers cannot accidentally believe an unimplemented constraint is enforced.
"""
import hashlib
import json
import math
from copy import deepcopy
from datetime import datetime, timezone

MODEL_TYPES = ("UseCaseDiagram", "ClassDiagram", "SequenceDiagram", "ActivityDiagram", "StateMachineDiagram")
REVIEW = ("Pending", "Confirmed", "Rejected", "Deferred")
RESULTS = ("Consistent", "Missing", "Conflict", "Unsupported", "Uncertain")
APPLICABILITY = ("Applicable", "Not Applicable", "Uncertain")


class ContractError(ValueError):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def sid(prefix, *values):
    return prefix + digest(values)[:16]


def obj(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def arr(schema, minimum=0):
    return {"type": "array", "items": schema, "minItems": minimum}


TEXT = {"type": "string", "minLength": 1}
STRING = {"type": "string"}
BOOL = {"type": "boolean"}
NUMBER = {"type": "number", "minimum": 0, "maximum": 1}
STRINGS = arr(TEXT)
SOURCE = obj(document_id=TEXT, start_line={"type": "integer", "minimum": 1},
             end_line={"type": "integer", "minimum": 1}, quote=TEXT)
SOURCES = arr(SOURCE, 1)

# Selectors never contain arbitrary executable expressions. A selector is an exact
# normalized kind/name pair; a blank kind means any business element.
SELECTOR = obj(kind=STRING, name=TEXT)
EXPECTATION = obj(id=TEXT, model_type={"enum": list(MODEL_TYPES)},
    rule={"enum": ["presence", "attribute", "relation", "multiplicity", "order", "path", "transition",
                     "guard", "actor", "objects", "atomic", "constraint", "forbidden"]},
    subject=SELECTOR, target=obj(kind=STRING, name=STRING), value=STRING,
    context=STRING, evidence=SOURCES, review_status={"enum": list(REVIEW)})
REQUIREMENT = obj(id=TEXT, text=TEXT, original_text=TEXT, actor=STRING, action=STRING,
    business_objects=STRINGS, preconditions=STRINGS, postconditions=STRINGS,
    conditions=STRINGS, constraints=STRINGS, source=SOURCES,
    origin={"enum": ["Explicit", "ConfirmedCandidate"]}, review_status={"enum": list(REVIEW)},
    expectations=arr(EXPECTATION))
REQUIREMENTS = obj(requirements=arr(REQUIREMENT, 1))
RELATIONSHIP = obj(target=TEXT, relation=TEXT, multiplicity=STRING, evidence=SOURCES)
BUSINESS_OBJECT = obj(id=TEXT, name=TEXT, attributes=STRINGS, states=STRINGS,
    methods=STRINGS, constraints=STRINGS, relationships=arr(RELATIONSHIP),
    requirement_ids=STRINGS, evidence=SOURCES, review_status={"enum": list(REVIEW)})
OBJECTS = obj(business_objects=arr(BUSINESS_OBJECT))
STEP = obj(id=TEXT, previous_step=STRING, actor=STRING, action=TEXT, business_objects=STRINGS,
           to_actor=STRING, postconditions=STRINGS, requirement_ids=STRINGS, evidence=SOURCES)
FLOW = obj(id=TEXT, condition=STRING, steps=arr(STEP))
UCS = obj(id=TEXT, intent=TEXT, role=STRING, preconditions=STRINGS, postconditions=STRINGS,
    basic_flow=arr(STEP, 1), alternative_flows=arr(FLOW), exception_flows=arr(FLOW),
    business_objects=STRINGS, requirement_ids=arr(TEXT, 1), evidence=SOURCES,
    review_status={"enum": list(REVIEW)})
USE_CASES = obj(use_cases=arr(UCS))
SCENARIO = obj(id=TEXT, use_case_id=TEXT, flow_id=TEXT,
    flow_type={"enum": ["Basic", "Alternative", "Exception"]}, steps=STRINGS,
    expected_results=STRINGS, requirement_ids=STRINGS)
CANDIDATE = obj(id=TEXT, text=TEXT, source_use_case=TEXT, related_test_scenario=TEXT,
    reasoning=TEXT, evidence=SOURCES, confidence=NUMBER, review_status={"enum": list(REVIEW)})
CANDIDATES = obj(candidates=arr(CANDIDATE), observations=STRINGS)
APPLICABILITY_ROW = obj(requirement_id=TEXT, model_type={"enum": list(MODEL_TYPES)},
    applicability={"enum": list(APPLICABILITY)}, reason=TEXT, evidence=SOURCES,
    review_status={"enum": list(REVIEW)})
APPLICABILITIES = obj(applicabilities=arr(APPLICABILITY_ROW))
# The provider returns decisions; authoritative requirement citations are bound
# by the caller from the verified requirement ID, without re-generating quotes.
APPLICABILITY_DECISIONS = obj(applicabilities=arr(obj(requirement_id=TEXT,
    model_type={"enum": list(MODEL_TYPES)}, applicability={"enum": list(APPLICABILITY)}, reason=TEXT)))
LINK = obj(requirement_id=TEXT, model_id=TEXT, model_type={"enum": list(MODEL_TYPES)},
    candidate_element_id=TEXT, is_related=BOOL, relation_type=TEXT, reason=TEXT,
    evidence=SOURCES, confidence=NUMBER, review_status={"enum": list(REVIEW)})
LINKS = obj(links=arr(LINK))
LINK_DECISIONS = obj(links=arr(obj(requirement_id=TEXT,candidate_element_id=TEXT,
    is_related=BOOL,relation_type=TEXT,reason=TEXT,confidence=NUMBER)))
SEMANTIC = obj(result={"enum": list(RESULTS)}, reasoning=TEXT, evidence=SOURCES,
               confidence=NUMBER)
SEMANTIC_DECISION = obj(result={"enum": list(RESULTS)}, reasoning=TEXT,
                        evidence_ids=arr(TEXT, 1), confidence=NUMBER)
CONFLICT_REVIEW = obj(pairs=arr(obj(left_id=TEXT, right_id=TEXT,
    relation={"enum": ["Duplicate", "Conflict", "Different", "Uncertain"]}, reason=TEXT, evidence=SOURCES)))


def validate(schema, value, path="$"):
    allowed = {"type", "enum", "properties", "required", "additionalProperties", "items",
               "minItems", "minLength", "minimum", "maximum"}
    if set(schema) - allowed:
        raise ContractError("Unsupported schema keywords: " + str(set(schema) - allowed))
    kind = schema.get("type")
    valid = {"object": lambda: isinstance(value, dict), "array": lambda: isinstance(value, list),
             "string": lambda: isinstance(value, str), "boolean": lambda: type(value) is bool,
             "integer": lambda: type(value) is int,
             "number": lambda: type(value) in (int, float) and math.isfinite(value)}
    if kind and (kind not in valid or not valid[kind]()):
        raise ContractError(f"{path}: expected {kind}")
    if "enum" in schema and value not in schema["enum"]:
        raise ContractError(f"{path}: invalid enum")
    if kind == "object":
        missing = set(schema.get("required", [])) - value.keys()
        extra = value.keys() - schema.get("properties", {}).keys()
        if missing or (extra and not schema.get("additionalProperties", True)):
            raise ContractError(f"{path}: missing {sorted(missing)}, unexpected {sorted(extra)}")
        for k, child in schema.get("properties", {}).items():
            if k in value:
                validate(child, value[k], path + "." + k)
    if kind == "array":
        if len(value) < schema.get("minItems", 0):
            raise ContractError(f"{path}: insufficient items")
        for i, child in enumerate(value):
            validate(schema["items"], child, f"{path}[{i}]")
    if kind == "string" and len(value.strip()) < schema.get("minLength", 0):
        raise ContractError(f"{path}: empty text")
    if kind in ("integer", "number"):
        if value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
            raise ContractError(f"{path}: outside bounds")
    return value


def unique(rows, label="IDs"):
    ids = [x["id"] for x in rows]
    if len(ids) != len(set(ids)):
        raise ContractError("Duplicate " + label)


def verify_sources(refs, documents, allowed_ids=None):
    index = {d["id"]: d for d in documents}
    for ref in refs:
        validate(SOURCE, ref)
        doc = index.get(ref["document_id"])
        if not doc or (allowed_ids is not None and doc["id"] not in allowed_ids):
            raise ContractError("Unknown or out-of-scope evidence document")
        a, b = ref["start_line"], ref["end_line"]
        lines = doc["text"].splitlines()
        if not 1 <= a <= b <= len(lines) or ref["quote"] not in "\n".join(lines[a-1:b]):
            raise ContractError("Evidence is not literal text at the specified lines")
    return refs


def citation(document, start, end=None):
    end = end or start
    return {"document_id": document["id"], "start_line": start, "end_line": end,
            "quote": "\n".join(document["text"].splitlines()[start-1:end])}


def all_steps(ucs):
    return ucs["basic_flow"] + [s for key in ("alternative_flows", "exception_flows") for f in ucs[key] for s in f["steps"]]


def confirmed_requirements(state):
    return [deepcopy(r) for r in state["requirements"] if r["review_status"] == "Confirmed"]
