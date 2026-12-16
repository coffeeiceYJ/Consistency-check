"""Manifest loading and end-to-end orchestration, independent of UI."""
import json
from copy import deepcopy
from pathlib import Path

from .contracts import ContractError, verify_sources, unique
from .requirements import read_document, extract, verify_requirements, verify_artifacts, scenarios_from_ucs
from .store import new_state, log, invalidate
from .uml import import_model
from .mapping import map_requirements
from .checks import check_project
from .obligations import ANALYSIS_VERSION
from .vendor.model_client import ModelError


def load_manifest(path, runner=None):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or not isinstance(data.get("requirements"), list) or not data["requirements"]:
        raise ContractError("Manifest requires a nonempty requirements path list")
    state = new_state(data.get("name", "ConsistencyCheck"))
    docs = [read_document(path.parent / p, document_id=f"REQ-DOC-{i}") for i, p in enumerate(data["requirements"], 1)]
    if sum(len(d["text"]) for d in docs) > 100_000:
        raise ContractError("Requirements exceed 100000 characters; split by business scope")
    if data.get("baseline"):
        baseline = json.loads((path.parent / data["baseline"]).read_text(encoding='utf-8-sig'))
        verify_requirements({"requirements": baseline["requirements"]}, docs)
        state["documents"] = docs
        state["requirements"] = baseline["requirements"]
        for field in ("business_objects", "use_cases"):
            state[field] = baseline.get(field, [])
            from .contracts import validate, OBJECTS, USE_CASES
            validate(OBJECTS if field == "business_objects" else USE_CASES, {field: state[field]})
            verify_artifacts({field: state[field]}, state, field)
        state["scenarios"] = scenarios_from_ucs(state["use_cases"])
        state["artifacts_stale"] = not bool(state["use_cases"])
        log(state, "structured_baseline_imported", source="manifest", confirmed=sum(r["review_status"]=="Confirmed" for r in state["requirements"]))
    else:
        if runner is None:
            raise ContractError("Raw natural-language extraction requires a configured LLM; offline mode accepts a reviewed structured baseline")
        extract(state, docs, runner)
    if not isinstance(data.get("models", []), list):
        raise ContractError("models must be a list")
    for i, spec in enumerate(data.get("models", []), 1):
        if not isinstance(spec, dict):
            raise ContractError("Each model needs path and model_type")
        import_model(state, read_document(path.parent / spec["path"], "model", f"MODEL-{i}"),
                     spec["model_type"], spec.get("scope_complete", False), spec.get("requirement_ids"))
    state["config"].update(data.get("config", {}))
    from .cli import validate_config
    validate_config(state["config"])
    state["synonyms"] = data.get("synonyms", [])
    return state


def run_checks(state, embedder, runner=None, affected_only=False):
    types = state["dirty_model_types"] if affected_only else None
    analysis_outdated=not state['runs'] or state['runs'][-1].get('analysis_version')!=ANALYSIS_VERSION
    if analysis_outdated:
        types = None
    if affected_only and not types and not analysis_outdated:
        # A human mapping/applicability review dirties checks, not retrieval.
        last_run = state['runs'][-1]
        if any(f['stage'] == 'model_scope' for f in last_run.get('failures', [])):
            types = None
        elif state["checks_stale"] or last_run['status']=='partial':
            return check_project(state, runner)
        else:
            log(state, "recheck_skipped", reason="no_changed_models_or_baseline")
            return state["issues"]
    # Transactional staging prevents a failed embedding/mapping stage from
    # replacing a previously reviewable result with a half-built mapping set.
    working = deepcopy(state)
    audit_start = len(state["audit"])
    if runner:
        runner.audit = working["audit"]
    try:
        from .obligations import build_obligations
        from .structural_mapping import map_obligations
        previous=working.get('obligation_baseline')
        build_obligations(working,runner)
        if previous!=working.get('obligation_baseline'):types=None
        map_obligations(working, embedder, runner, types)
        result = check_project(working, runner, types)
    except (ContractError, ValueError, ModelError) as exc:
        state["audit"].extend(working["audit"][audit_start:])
        if runner:
            runner.audit = state["audit"]
        log(state, "pipeline_failed", kind=type(exc).__name__)
        state["checks_stale"] = True
        raise
    state.clear()
    state.update(working)
    return result
