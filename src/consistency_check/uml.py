"""Unified parsing API, stable per-document IDs and explicit diagnostics."""
import json
import re
from copy import deepcopy

from .contracts import ContractError, MODEL_TYPES, citation, unique
from .parsers import sequence, activity, state_machine
from .vendor.usecase_parser import parse_diagram as parse_usecase
from .vendor.domain_parser import parse_diagram as parse_domain
from .store import invalidate, log


def _legacy(document, model_type):
    doc = {**document, "file": document["name"], "lines": document["text"].splitlines()}
    parsed = (parse_usecase if model_type == "UseCaseDiagram" else parse_domain)(doc)
    elements = []
    for key in ("elements", "attributes", "operations", "relations", "notes", "groups"):
        for row in parsed.get(key, []):
            properties = {k: deepcopy(v) for k, v in row.items() if k not in {"id", "label", "kind", "evidence", "text"}}
            if key == "relations" and "ends" in row:
                properties.update(source=row["ends"][0]["class_id"], target=row["ends"][1]["class_id"])
            name = row.get("label", row.get("text", ""))
            if not name and key == "relations":
                lookup = {r["id"]: r["label"] for r in parsed["elements"]}
                name = f"{lookup.get(properties.get('source'), '')} {row['kind']} {lookup.get(properties.get('target'), '')}"
            refs = [{k: v for k, v in ref.items() if k != "file"} for ref in row["evidence"]]
            elements.append({"id": row["id"], "kind": "constraint" if key == "notes" else row["kind"],
                             "name": name, "original_name": name, "properties": properties, "evidence": refs})
    return {"id": document["id"], "model_type": model_type, "name": document["name"],
            "elements": elements, "complete": parsed["complete"], "diagnostics": parsed["diagnostics"]}


KINDS = {
    "UseCaseDiagram": {"actor", "usecase", "association", "include", "extend", "generalization", "constraint", "rectangle", "package", "frame"},
    "ClassDiagram": {"class", "entity", "interface", "enum", "datatype", "attribute", "operation", "enum_value", "association", "composition", "aggregation", "generalization", "realization", "dependency", "constraint", "package", "namespace", "rectangle", "frame"},
    "SequenceDiagram": {"lifeline", "message", "combined_fragment", "operand", "constraint"},
    "ActivityDiagram": {"initial", "final", "action", "control_flow", "object_flow", "object", "decision", "merge", "fork", "join", "swimlane", "constraint"},
    "StateMachineDiagram": {"initial", "final", "state", "transition", "constraint"}}

MODEL_LABELS = dict(zip(MODEL_TYPES, ('用例图', '领域类图', '顺序图', '活动图', '状态机图')))


def obvious_model_type(document):
    """Identify only unambiguous syntax. Common arrows and actor names are shared."""
    text = document['text'].lstrip('\ufeff')
    if document['name'].lower().endswith('.json'):
        raw = json.loads(text)
        return raw.get('model_type') if isinstance(raw, dict) else None
    markers = {
        'UseCaseDiagram': r'^\s*(?:usecase\s+|\([^)]*\)\s+as\s+)',
        'ClassDiagram': r'^\s*(?:(?:abstract\s+)?class|enum|interface|datatype)\s+',
        'SequenceDiagram': r'^\s*(?:participant|boundary|control|database|collections|queue|autonumber|alt|critical)\b',
        'ActivityDiagram': r'^\s*(?:start\s*$|\|[^|]+\||:[^;]+;\s*$|if\s*\()',
        'StateMachineDiagram': r'^\s*(?:state\s+|\[\*\]\s*[-.]+>)',
    }
    kinds = [kind for kind, pattern in markers.items() if re.search(pattern, text, re.M | re.I)]
    return kinds[0] if len(kinds) == 1 else None


def _json_model(document, model_type):
    raw = json.loads(document["text"])
    if not isinstance(raw, dict) or set(raw) != {"model_type", "elements"} or raw["model_type"] != model_type or not isinstance(raw["elements"], list):
        raise ContractError("Model JSON needs model_type and elements")
    unique(raw["elements"])
    out = {"id": document["id"], "model_type": model_type, "name": document["name"],
           "elements": [], "complete": True, "diagnostics": []}
    remap = {e["id"]: document["id"] + ':' + e["id"] for e in raw["elements"]}
    for item in raw["elements"]:
        if set(item) != {"id", "kind", "name", "properties"} or not isinstance(item["properties"], dict):
            raise ContractError("Invalid common model element fields")
        if not all(isinstance(item[k], str) for k in ("id", "kind", "name")) or not item["id"]:
            raise ContractError("Invalid model element identity/name")
        properties = deepcopy(item["properties"])
        for k in ("source", "target", "owner", "parent", "fragment"):
            if properties.get(k):
                if properties[k] not in remap:
                    raise ContractError("Unknown JSON element reference: " + k)
                properties[k] = remap[properties[k]]
        if properties.get("contexts") or properties.get("ends"):
            raise ContractError("JSON nested contexts/ends not supported; use PlantUML for fragments and multiplicities")
        lines = document["text"].splitlines()
        needle = json.dumps(item["id"], ensure_ascii=False)
        line = next((i for i, s in enumerate(lines, 1) if '"id"' in s and needle in s), 1)
        out["elements"].append({"id": remap[item["id"]], "kind": item["kind"], "name": item["name"],
            "original_name": item["name"], "properties": properties, "evidence": [citation(document, line)]})
    return out


def parse_model(document, model_type, scope_complete=False, requirement_ids=None):
    if model_type not in MODEL_TYPES:
        raise ContractError("Unknown model type")
    if type(scope_complete) is not bool:
        raise ContractError("scope_complete must be boolean")
    if document["name"].lower().endswith('.json'):
        out = _json_model(document, model_type)
    elif model_type in ("UseCaseDiagram", "ClassDiagram"):
        out = _legacy(document, model_type)
    else:
        out = {"SequenceDiagram": sequence, "ActivityDiagram": activity, "StateMachineDiagram": state_machine}[model_type](document)
    out.update(scope_complete=scope_complete, requirement_ids=list(requirement_ids or []))
    if not document["name"].lower().endswith('.json'):
        lines = [s.strip() for s in document["text"].splitlines()]
        starts = [i for i,s in enumerate(lines) if s.startswith('@startuml')]
        ends = [i for i,s in enumerate(lines) if s == '@enduml']
        if starts and ends and (starts[0] >= ends[0] or any(s and not s.startswith("'") for s in lines[:starts[0]] + lines[ends[0]+1:])):
            out["complete"] = False
            out["diagnostics"].append({"line": 1, "message": "Unexpected content outside diagram boundaries"})
    unique(out["elements"])
    ids = {e["id"] for e in out["elements"]}
    for e in out["elements"]:
        if e["kind"] not in KINDS[model_type]:
            out["complete"] = False
            out["diagnostics"].append({"line": e["evidence"][0]["start_line"], "message": "Unsupported element kind: " + e["kind"]})
        for key in ("source", "target", "owner"):
            if e["properties"].get(key) and e["properties"][key] not in ids:
                raise ContractError("Parser emitted a dangling reference")
        props = e["properties"]
        if e["kind"] in {"message", "control_flow", "object_flow", "transition", "association", "include", "extend", "generalization", "realization", "composition", "aggregation", "dependency"}:
            if not all(isinstance(props.get(k), str) and props[k] in ids for k in ("source", "target")):
                raise ContractError("Relationship/message requires known source and target IDs")
        if e["kind"] in {"attribute", "operation", "enum_value"} and props.get("owner") not in ids:
            raise ContractError("Class member requires a known owner ID")
        if e["kind"] == "message" and (type(props.get("order")) is not int or props["order"] < 1):
            raise ContractError("Message order must be a positive integer")
        for key in ("guard", "event", "effect", "type"):
            if key in props and not isinstance(props[key], str):
                raise ContractError("Element property must be text: " + key)
        for key in ("inputs", "outputs"):
            if key in props and (not isinstance(props[key], list) or any(not isinstance(s, str) for s in props[key])):
                raise ContractError("Activity inputs/outputs must be string lists")
    if not out["elements"]:
        out["complete"] = False
        out["diagnostics"].append({"line": 1, "message": "No model elements parsed"})
    return out


def import_model(state, document, model_type, scope_complete=False, requirement_ids=None, *, preflight=False):
    # Manifest imports use MODEL-N, while interactive imports derive IDs from
    # filenames. Re-uploading the same filename must replace, not duplicate it.
    if document["id"] not in {m["id"] for m in state["models"]}:
        by_name = [m for m in state["models"] if m["name"] == document["name"]]
        if len(by_name) == 1:
            document = {**document, "id": by_name[0]["id"]}
    if any(d["id"] == document["id"] and d["kind"] != "model" for d in state["documents"]):
        raise ContractError("Model ID collides with a requirement source document")
    known = {r["id"] for r in state["requirements"]}
    if requirement_ids and not set(requirement_ids) <= known:
        raise ContractError("Model scope contains unknown requirement IDs")
    try:
        detected = obvious_model_type(document) if preflight else None
        if detected in MODEL_LABELS and detected != model_type:
            raise ContractError(f'{document["name"]} 的内容属于{MODEL_LABELS[detected]}，请重新选择图类型。')
        parsed = parse_model(document, model_type, scope_complete, requirement_ids)
    except json.JSONDecodeError as exc:
        if not preflight:
            raise
        raise ContractError(f'{document["name"]} 的 JSON 格式无效，第 {exc.lineno} 行。') from None
    if preflight and not parsed['elements']:
        raise ContractError(f'{document["name"]} 未解析出 UML 元素，请核对图类型和文件内容。')
    # Type changes invalidate both old and new results.
    previous = [m["model_type"] for m in state["models"] if m["id"] == parsed["id"]]
    state["documents"] = [d for d in state["documents"] if d["id"] != document["id"]] + [document]
    state["models"] = [m for m in state["models"] if m["id"] != parsed["id"]] + [parsed]
    invalidate(state, previous + [model_type])
    log(state, "model_imported", id=parsed["id"], model_type=model_type, complete=parsed["complete"])
    return parsed
