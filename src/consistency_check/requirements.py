"""Source-grounded requirements, UCS, scenario review and human baseline."""
import re
import hashlib
import unicodedata
from copy import deepcopy
from pathlib import Path

from .contracts import (ContractError, REQUIREMENTS, OBJECTS, USE_CASES, CANDIDATES,
    CONFLICT_REVIEW, REVIEW, REQUIREMENT, BUSINESS_OBJECT, UCS, validate, unique,
    verify_sources, citation, sid, all_steps)
from .store import log, invalidate


def read_document(path, kind="requirement", document_id=None):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in ({".md", ".txt"} if kind == "requirement" else {".puml", ".plantuml", ".json"}):
        raise ContractError("Unsupported input format: " + suffix)
    return make_document(path.name, path.read_text(encoding="utf-8-sig"), kind, document_id)


def make_document(name, text, kind="requirement", document_id=None):
    if not isinstance(text, str) or not text.strip() or len(text) > 100_000:
        raise ContractError("Input must contain 1–100000 characters")
    return {"id": document_id or sid("DOC-", kind, name), "kind": kind, "name": name,
            "text": text, "sha256": hashlib.sha256(text.encode('utf-8')).hexdigest()}


def _walk_evidence(value, documents, allowed=None):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("source", "evidence") and isinstance(child, list):
                verify_sources(child, documents, allowed)
            else:
                _walk_evidence(child, documents, allowed)
    elif isinstance(value, list):
        for child in value:
            _walk_evidence(child, documents, allowed)


def verify_requirements(data, documents):
    validate(REQUIREMENTS, data)
    unique(data["requirements"])
    allowed = {d["id"] for d in documents if d["kind"] == "requirement"}
    _walk_evidence(data, documents, allowed)
    unique([e for r in data["requirements"] for e in r["expectations"]], "expectation IDs")
    for r in data["requirements"]:
        if not any(r["original_text"] in s["quote"] for s in r["source"]):
            raise ContractError("original_text must be literal requirement source text")
        for exp in r["expectations"]:
            for ref in exp["evidence"]:
                if not any(ref["document_id"] == a["document_id"] and a["start_line"] <= ref["start_line"] <= ref["end_line"] <= a["end_line"] for a in r["source"]):
                    raise ContractError("Expectation evidence must be within its parent requirement sources")
    return data


def extract(state, documents, runner):
    """LLM only sees requirements, not model contents or fixture labels."""
    ids = {d["id"] for d in documents}
    if not documents or sum(len(d["text"]) for d in documents) > 100_000:
        raise ContractError("Import 1–100000 requirement characters at a time")
    if len(ids) != len(documents) or ids & {d["id"] for d in state["documents"]}:
        raise ContractError("Document IDs already exist; replace through explicit edit")
    # Include existing IDs to let the extractor avoid collisions on later imports;
    # no previous model content is disclosed to requirements extraction.
    data = runner.run("requirements", {"documents": documents, "reserved_requirement_ids": [r["id"] for r in state["requirements"]]}, REQUIREMENTS,
                      lambda data: verify_requirements(data, documents))
    if {r["id"] for r in data["requirements"]} & {r["id"] for r in state["requirements"]}:
        raise ContractError("Requirement IDs collide with existing baseline")
    state["documents"].extend(deepcopy(documents))
    for r in data["requirements"]:
        r["origin"], r["review_status"] = "Explicit", "Pending"
        for e in r["expectations"]:
            e["review_status"] = "Pending"
    state["requirements"].extend(data["requirements"])
    invalidate(state, requirements_changed=True)
    log(state, "requirements_extracted", count=len(data["requirements"]))
    return data["requirements"]


def verify_artifacts(data, state, kind):
    requirement_ids = {r["id"] for r in state["requirements"] if r["review_status"] == "Confirmed"}
    rows = data[kind]
    unique(rows)
    _walk_evidence(rows, state["documents"], {d["id"] for d in state["documents"] if d["kind"] == "requirement"})
    for row in rows:
        if not row["requirement_ids"] or not set(row["requirement_ids"]) <= requirement_ids:
            raise ContractError("Artifact refers to an unconfirmed or unknown requirement")
        if kind == "use_cases":
            steps = all_steps(row)
            unique(steps, "UCS step IDs")
            flows = [row["basic_flow"]] + [f["steps"] for k in ("alternative_flows", "exception_flows") for f in row[k]]
            flow_ids = [f["id"] for k in ("alternative_flows", "exception_flows") for f in row[k]]
            if len(flow_ids) != len(set(flow_ids)) or "Basic" in flow_ids:
                raise ContractError("UCS flow IDs must be distinct and cannot be Basic")
            known = {s["id"] for s in steps}
            for flow in flows:
                seen = set()
                for s in flow:
                    if s["previous_step"] and s["previous_step"] not in known:
                        raise ContractError("Unknown previous UCS step")
                    if not set(s["requirement_ids"]) <= set(row["requirement_ids"]):
                        raise ContractError("Step requirement outside use case")
                    if s["id"] == s["previous_step"]:
                        raise ContractError("Self-referencing UCS step")
                    seen.add(s["id"])
            predecessors = {s["id"]: s["previous_step"] for s in steps}
            for start in predecessors:
                chain, current = set(), start
                while current:
                    if current in chain:
                        raise ContractError("Cyclic UCS previous_step dependencies")
                    chain.add(current)
                    current = predecessors.get(current, "")
    return data


def scenarios_from_ucs(use_cases):
    scenarios = []
    for ucs in use_cases:
        flows = [("Basic", "Basic", ucs["basic_flow"])]
        flows += [(kind, f["id"], f["steps"]) for key, kind in
                  (("alternative_flows", "Alternative"), ("exception_flows", "Exception")) for f in ucs[key]]
        for kind, flow_id, steps in flows:
            scenarios.append({"id": sid("TEST-", ucs["id"], flow_id), "use_case_id": ucs["id"],
                "flow_id": flow_id, "flow_type": kind, "steps": [s["action"] for s in steps],
                "expected_results": list(dict.fromkeys([p for s in steps for p in s["postconditions"]] +
                                                        (ucs["postconditions"] if kind == "Basic" else []))),
                "requirement_ids": ucs["requirement_ids"]})
    return scenarios


def verify_candidates(data, state):
    unique(data["candidates"])
    scenarios = {s["id"]: s for s in state["scenarios"]}
    cases = {u["id"] for u in state["use_cases"]}
    for c in data["candidates"]:
        test = scenarios.get(c["related_test_scenario"])
        if c["source_use_case"] not in cases or not test or test["use_case_id"] != c["source_use_case"]:
            raise ContractError("Candidate must reference a matching UCS and test scenario")
        verify_sources(c["evidence"], state["documents"],
                       {d["id"] for d in state["documents"] if d["kind"] == "requirement"})
    return data


def normalized_text(text):
    # Ignore typography, not operators: 'capacity < 5' and 'capacity > 5'
    # must remain distinct candidates so a conflict can be reviewed.
    return re.sub(r"\s+", "", unicodedata.normalize('NFKC', text).casefold()).rstrip('.。!！?？;；')


def merge_candidates(state, candidates):
    lookup = {normalized_text(c["text"]): c for c in state["candidates"]}
    existing_ids = {c["id"] for c in state["candidates"]}
    for incoming in candidates:
        c = deepcopy(incoming)
        text = normalized_text(c["text"])
        if text in lookup:
            log(state, "duplicate_candidate", candidate_id=lookup[text]["id"])
            continue
        if c["id"] in existing_ids:
            c["id"] = sid("CAND-", c["id"], text)
        c["review_status"] = "Pending"
        state["candidates"].append(c)
        lookup[text] = c
        existing_ids.add(c["id"])


def build_artifacts(state, runner):
    baseline = [r for r in state["requirements"] if r["review_status"] == "Confirmed"]
    if not baseline:
        raise ContractError("Confirm explicit requirements before generating UCS")
    objects = runner.run("objects", {"requirements": baseline}, OBJECTS,
                         lambda d: verify_artifacts(d, state, "business_objects"))
    for row in objects["business_objects"]:
        row["review_status"] = "Pending"
    # Keep manually confirmed object edits; generated objects remain proposals.
    confirmed = [o for o in state["business_objects"] if o["review_status"] == "Confirmed"]
    confirmed_names = {normalized_text(o["name"]) for o in confirmed}
    merged_objects = confirmed + [o for o in objects["business_objects"]
        if normalized_text(o["name"]) not in confirmed_names and o["id"] not in {x["id"] for x in confirmed}]
    use_cases = runner.run("ucs", {"requirements": baseline, "business_objects": merged_objects},
        USE_CASES, lambda d: verify_artifacts(d, state, "use_cases"))
    for row in use_cases["use_cases"]:
        row["review_status"] = "Pending"
    state["business_objects"] = merged_objects
    state["use_cases"] = use_cases["use_cases"]
    state["scenarios"] = scenarios_from_ucs(state["use_cases"])
    review = runner.run("scenario_review", {"requirements": baseline, "use_cases": state["use_cases"],
        "scenarios": state["scenarios"]}, CANDIDATES, lambda d: verify_candidates(d, state))
    merge_candidates(state, review["candidates"])
    log(state, "scenario_review", observations=review["observations"])
    state["artifacts_stale"] = False
    invalidate(state)
    return review


def analyze_candidate_relations(state, runner):
    rows = [{"id": r["id"], "text": r["text"], "source": r["source"]} for r in state["requirements"]]
    rows += [{"id": c["id"], "text": c["text"], "source": c["evidence"]} for c in state["candidates"]]
    ids = {r["id"] for r in rows}
    def verify(data):
        for pair in data["pairs"]:
            if pair["left_id"] not in ids or pair["right_id"] not in ids or pair["left_id"] == pair["right_id"]:
                raise ContractError("Invalid candidate comparison IDs")
            verify_sources(pair["evidence"], state["documents"])
    data = runner.run("candidate_relations", {"items": rows}, CONFLICT_REVIEW, verify)
    state["candidate_relations"] = data["pairs"]
    log(state, "candidate_relations_reviewed", count=len(data["pairs"]))
    return data


def review_requirement(state, requirement_id, status):
    if status not in REVIEW:
        raise ContractError("Invalid review status")
    row = next((r for r in state["requirements"] if r["id"] == requirement_id), None)
    if not row:
        raise ContractError("Unknown requirement")
    previous = row["review_status"]
    row["review_status"] = status
    for e in row["expectations"]:
        e["review_status"] = status
    invalidate(state, requirements_changed=True)
    log(state, "requirement_review", id=requirement_id, previous=previous, status=status)


def edit_requirement(state, requirement):
    validate(REQUIREMENT, requirement)
    verify_requirements({"requirements": [requirement]}, state["documents"])
    existing = next((i for i, r in enumerate(state["requirements"]) if r["id"] == requirement["id"]), None)
    if existing is None:
        raise ContractError("Unknown requirement to edit")
    revised = deepcopy(requirement)
    revised["origin"] = state["requirements"][existing]["origin"]
    revised["review_status"] = "Pending"
    for e in revised["expectations"]:
        e["review_status"] = "Pending"
    state["requirements"][existing] = revised
    invalidate(state, requirements_changed=True)
    log(state, "requirement_edited", id=revised["id"])


def edit_object(state, item=None, delete_id=None):
    original = next((o for o in state["business_objects"] if item and o["id"] == item.get("id")), None)
    if delete_id:
        if not any(o["id"] == delete_id for o in state["business_objects"]):
            raise ContractError("Unknown business object")
        state["business_objects"] = [o for o in state["business_objects"] if o["id"] != delete_id]
    else:
        validate(BUSINESS_OBJECT, item)
        verify_artifacts({"business_objects": [item]}, state, "business_objects")
        state["business_objects"] = [o for o in state["business_objects"] if o["id"] != item["id"]] + [deepcopy(item)]
    content_changed = bool(delete_id) or original is None or {k:v for k,v in original.items() if k != 'review_status'} != {k:v for k,v in item.items() if k != 'review_status'}
    invalidate(state, requirements_changed=content_changed)
    log(state, "business_object_edited", id=delete_id or item["id"], deleted=bool(delete_id))


def edit_ucs(state, item, confirm=False):
    if state["artifacts_stale"]:
        raise ContractError("Regenerate UCS after baseline changes before editing or confirming old flows")
    validate(UCS, item)
    verify_artifacts({"use_cases": [item]}, state, "use_cases")
    if not any(u["id"] == item["id"] for u in state["use_cases"]):
        raise ContractError("Unknown UCS")
    row = deepcopy(item)
    row["review_status"] = "Confirmed" if confirm else "Pending"
    state["use_cases"] = [u for u in state["use_cases"] if u["id"] != item["id"]] + [row]
    state["scenarios"] = scenarios_from_ucs(state["use_cases"])
    invalidate(state)
    log(state, "ucs_reviewed" if confirm else "ucs_edited", id=item["id"])


def review_candidate(state, candidate_id, status, runner=None, structured=None, acknowledge_conflicts=False):
    if status not in REVIEW:
        raise ContractError("Invalid review status")
    c = next((c for c in state["candidates"] if c["id"] == candidate_id), None)
    if not c:
        raise ContractError("Unknown candidate")
    promoted_id = sid("R-CAND-", candidate_id)
    if status == "Confirmed":
        conflicts = [p for p in state["candidate_relations"] if candidate_id in (p["left_id"], p["right_id"])
                     and p["relation"] in ("Duplicate", "Conflict")]
        if conflicts and not acknowledge_conflicts:
            raise ContractError("Review candidate duplicate/conflict evidence and explicitly acknowledge before confirmation")
        # Confirmation is a human action; the model cannot supply this status.
        doc = make_document("confirmed-" + candidate_id + ".txt", c["text"], document_id="HUMAN-" + candidate_id)
        if structured is None:
            if runner is None:
                raise ContractError("Confirmation requires structured requirement JSON or a configured LLM")
            data = runner.run("requirements", {"documents": [doc]}, REQUIREMENTS,
                              lambda d: verify_requirements(d, [doc]))
            if len(data["requirements"]) != 1:
                raise ContractError("Review atomic candidate text before promotion; expected one requirement")
            structured = data["requirements"][0]
        verify_requirements({"requirements": [structured]}, [doc])
        r = deepcopy(structured)
        r.update(id=promoted_id, origin="ConfirmedCandidate", review_status="Confirmed")
        for e in r["expectations"]:
            e["id"] = sid("EXP-", promoted_id, e["id"])
            e["review_status"] = "Confirmed"
        state["requirements"] = [x for x in state["requirements"] if x["id"] != promoted_id] + [r]
        state["documents"] = [d for d in state["documents"] if d["id"] != doc["id"]] + [doc]
    else:
        state["requirements"] = [r for r in state["requirements"] if r["id"] != promoted_id]
    c["review_status"] = status
    invalidate(state, requirements_changed=True)
    log(state, "candidate_review", id=candidate_id, status=status, conflicts_acknowledged=acknowledge_conflicts)
    return promoted_id if status == "Confirmed" else None
