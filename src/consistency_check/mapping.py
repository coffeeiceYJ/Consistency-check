"""Typed explicit terminology, independent applicability and real Top-K filtering."""
import math
import re
import unicodedata
from copy import deepcopy
from collections import defaultdict, deque

from .contracts import (ContractError, APPLICABILITIES, APPLICABILITY_DECISIONS, LINKS, LINK_DECISIONS, MODEL_TYPES, REVIEW,
                         validate, verify_sources, confirmed_requirements)
from .providers import validate_vectors, StageFailure
from .store import log


def key(text):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', text).casefold())


def concept_type(kind):
    if kind in {"class", "entity", "object", "business_object", "datatype"}:
        return "business_object"
    if kind in {"actor", "lifeline", "role", "swimlane"}:
        return "actor"
    if kind in {"usecase", "action", "message", "operation", "transition"}:
        return "action"
    return kind


class Normalizer:
    def __init__(self, synonyms=()):
        self.lookup = {}
        for row in synonyms:
            if set(row) != {"canonical", "aliases", "concept_type", "review_status"}:
                raise ContractError("Invalid synonym fields")
            if not isinstance(row["canonical"], str) or not row["canonical"].strip() or not isinstance(row["aliases"], list):
                raise ContractError("Invalid synonym term")
            if row["review_status"] not in REVIEW:
                raise ContractError("Invalid synonym review")
            if row["review_status"] != "Confirmed":
                continue
            if not isinstance(row["concept_type"], str) or not row["concept_type"]:
                raise ContractError("Synonym requires a concept type")
            for name in [row["canonical"]] + row["aliases"]:
                if not isinstance(name, str) or not name.strip():
                    raise ContractError("Invalid alias")
                token = (concept_type(row["concept_type"]), key(name))
                if token in self.lookup and self.lookup[token] != row["canonical"]:
                    raise ContractError("Conflicting confirmed aliases")
                self.lookup[token] = row["canonical"]

    def normalize(self, text, kind):
        return self.lookup.get((concept_type(kind), key(text)), text)

    def equal(self, first, second, kind):
        return key(self.normalize(first, kind)) == key(self.normalize(second, kind))

    def representation(self, element):
        normalized = self.normalize(element["name"], element["kind"])
        props = element["properties"]
        context = " ".join(str(props.get(k, "")) for k in ("guard", "event", "effect", "inputs", "outputs", "type", "source_name", "target_name", "owner_name", "context_guards"))
        return {"original_name": element["name"], "normalized_name": normalized,
                "text": f"{element['kind']} {normalized} {context}".strip()}


def requirement_text(requirement, normalizer):
    objects = [normalizer.normalize(x, "business_object") for x in requirement["business_objects"]]
    actor = normalizer.normalize(requirement["actor"], "actor")
    return " ".join([requirement["text"], actor, requirement["action"], *objects,
                     *requirement["preconditions"], *requirement["postconditions"], *requirement["constraints"]])


def cosine(a, b):
    if len(a) != len(b) or not a:
        raise ContractError("Incompatible vectors")
    # hypot avoids overflowing with unusually large but finite provider values.
    na, nb = math.hypot(*a), math.hypot(*b)
    if not na or not nb or not math.isfinite(na) or not math.isfinite(nb):
        raise ContractError("Invalid vector norm")
    return max(-1., min(1., sum((x/na)*(y/nb) for x, y in zip(a, b))))


def retrieve(requirement, model, embedder, k=5, threshold=.15, normalizer=None):
    if type(k) is not int or not 1 <= k <= 100:
        raise ContractError("top_k must be an integer from 1 to 100")
    if type(threshold) not in (int, float) or not math.isfinite(threshold) or not -1 <= threshold <= 1:
        raise ContractError("threshold must be finite and between -1 and 1")
    normalizer = normalizer or Normalizer()
    elements = model["elements"]
    index = {e["id"]: e for e in elements}
    reps = []
    for e in elements:
        props = dict(e["properties"])
        for field in ("source", "target", "owner"):
            endpoint = index.get(props.get(field))
            if endpoint:
                props[field + "_name"] = normalizer.normalize(endpoint["name"], endpoint["kind"])
        props["context_guards"] = [c.get("guard", "") for c in props.get("contexts", [])]
        reps.append(normalizer.representation({**e, "properties": props}))
    if not elements:
        return []
    vectors = validate_vectors(embedder.embed([requirement_text(requirement, normalizer)] + [r["text"] for r in reps]), len(elements)+1)
    scored = [{"element_id": e["id"], "similarity": cosine(vectors[0], v), **rep}
              for e, v, rep in zip(elements, vectors[1:], reps)]
    return sorted([r for r in scored if r["similarity"] >= threshold],
                  key=lambda r: (-r["similarity"], r["element_id"]))[:k]


def analyze_applicability(requirements, model_types, documents, runner=None):
    requested = set(model_types)
    if not requested <= set(MODEL_TYPES):
        raise ContractError('Unsupported applicability model type')
    model_types = [mt for mt in MODEL_TYPES if mt in requested]
    if not requirements or not model_types:
        return []
    if runner is None:
        rows = []
        for r in requirements:
            for mt in model_types:
                explicit = any(e["model_type"] == mt and e["review_status"] == "Confirmed" for e in r["expectations"])
                rows.append({"requirement_id": r["id"], "model_type": mt,
                    "applicability": "Applicable" if explicit else "Uncertain",
                    "reason": "已人工确认此类图的检查约束" if explicit else "离线模式无法判断表达职责，请人工确认",
                    "evidence": deepcopy(r["source"]), "review_status": "Confirmed" if explicit else "Pending"})
        return rows
    # Modeling responsibility does not need all generated expectations or model
    # elements. Keep source-grounded fields and bound the response cardinality.
    fields = ('id','text','actor','action','business_objects','preconditions','postconditions','conditions','constraints','source')
    inputs = [{field:deepcopy(r[field]) for field in fields} for r in requirements]
    expected = {(r['id'], mt) for r in inputs for mt in model_types}
    if len({r['id'] for r in inputs}) != len(inputs):
        raise ContractError('Duplicate requirement IDs in applicability input')
    size = max(1, 15 // len(model_types))
    batches = deque((inputs[start:start+size], model_types) for start in range(0,len(inputs),size))
    rows = []
    while batches:
        batch_requirements, batch_types = batches.popleft()
        by_id = {r['id']:r for r in batch_requirements}
        batch_expected = {(r['id'],mt) for r in batch_requirements for mt in batch_types}
        def verify(data):
            pairs = [(a['requirement_id'],a['model_type']) for a in data['applicabilities']]
            if set(pairs) != batch_expected or len(pairs) != len(batch_expected):
                raise ContractError('Applicability must cover every batch requirement/type pair exactly once')
        try:
            data = runner.run('applicability', {'requirements':batch_requirements,'model_types':batch_types}, APPLICABILITY_DECISIONS, verify)
        except StageFailure as error:
            if error.diagnostic.get('failure_kind') != 'truncated_output':
                raise
            if len(batch_requirements)>1:
                middle=len(batch_requirements)//2
                children=[(batch_requirements[:middle],batch_types),(batch_requirements[middle:],batch_types)]
            elif len(batch_types)>1:
                middle=len(batch_types)//2
                children=[(batch_requirements,batch_types[:middle]),(batch_requirements,batch_types[middle:])]
            else:
                raise
            log({'audit':runner.audit},'llm_batch_split',stage='applicability',pairs=len(batch_expected),
                child_pairs=[len(rs)*len(ts) for rs,ts in children])
            batches.extendleft(reversed(children))
            continue
        for row in data['applicabilities']:
            source=by_id[row['requirement_id']]['source']
            verify_sources(source,documents)
            row['evidence']=deepcopy(source)
            row['review_status']='Pending'
        validate(APPLICABILITIES,data)
        rows.extend(data['applicabilities'])
    pairs=[(row['requirement_id'],row['model_type']) for row in rows]
    if set(pairs)!=expected or len(pairs)!=len(expected):
        raise ContractError('Merged applicability batches are incomplete or duplicated')
    return rows


def _verify_links(data, requirement, model, candidates, documents):
    selected = {r["element_id"] for r in candidates}
    links = data["links"]
    ids = [r["candidate_element_id"] for r in links]
    if len(ids) != len(set(ids)) or set(ids) != selected:
        raise ContractError("Mapping must judge exactly the selected Top-K candidates")
    index = {e["id"]: e for e in model["elements"]}
    for row in links:
        if (row["requirement_id"], row["model_id"], row["model_type"]) != (requirement["id"], model["id"], model["model_type"]):
            raise ContractError("Mapping IDs/type do not match this task")
        element = index[row["candidate_element_id"]]
        neighbors = candidate_neighbors(element, index)
        anchors = requirement["source"] + element["evidence"] + [a for n in neighbors for a in n["evidence"]]
        verify_sources(row["evidence"], documents, {a["document_id"] for a in anchors})
        for ref in row["evidence"]:
            if not any(ref["document_id"] == a["document_id"] and a["start_line"] <= ref["start_line"] <= ref["end_line"] <= a["end_line"] for a in anchors):
                raise ContractError("Mapping evidence is outside requirement/candidate anchors")
        if row["is_related"] and not any(ref["document_id"] == model["id"] for ref in row["evidence"]):
            raise ContractError("Related mapping requires model evidence")
        if row["is_related"] and not any(ref["document_id"] == a["document_id"] and a["start_line"] <= ref["start_line"] <= ref["end_line"] <= a["end_line"] for ref in row["evidence"] for a in element["evidence"]):
            raise ContractError("Related mapping must cite the selected element itself")


def candidate_neighbors(element, index):
    """Endpoint identities of the selected element, not additional candidates."""
    ids = {element["properties"].get(k) for k in ("source", "target", "owner")}
    return [{k: index[i][k] for k in ("id", "kind", "name", "evidence")} for i in sorted(i for i in ids if i in index)]


def judge_mapping_tasks(tasks, model, documents, runner):
    """Judge only retrieved pairs, then bind verified source/model anchors by ID."""
    index={e['id']:e for e in model['elements']}
    requirements={r['id']:r for r,_ in tasks}
    pairs=[(r['id'],candidate) for r,candidates in tasks for candidate in candidates]
    expected={(rid,c['element_id']) for rid,c in pairs}
    if len(expected)!=len(pairs):
        raise ContractError('Duplicate selected mapping pairs')
    batches=deque(pairs[i:i+15] for i in range(0,len(pairs),15))
    links=[]
    fields=('id','text','actor','action','business_objects','preconditions','postconditions','conditions','constraints')
    while batches:
        batch=batches.popleft();grouped={}
        for rid,candidate in batch:
            task=grouped.setdefault(rid,{'requirement':{k:deepcopy(requirements[rid][k]) for k in fields},'candidates':[]})
            element=index[candidate['element_id']]
            task['candidates'].append({'similarity':candidate['similarity'],
                'element':{k:deepcopy(element[k]) for k in ('id','kind','name','properties')},
                'endpoint_context':[{k:neighbor[k] for k in ('id','kind','name')} for neighbor in candidate_neighbors(element,index)]})
        batch_expected={(rid,c['element_id']) for rid,c in batch}
        def verify(data):
            actual=[(row['requirement_id'],row['candidate_element_id']) for row in data['links']]
            if set(actual)!=batch_expected or len(actual)!=len(batch_expected):
                raise ContractError('Mapping must judge exactly the selected requirement/candidate pairs')
        try:
            data=runner.run('mapping',{'model_type':model['model_type'],'tasks':list(grouped.values())},LINK_DECISIONS,verify)
        except StageFailure as error:
            if error.diagnostic.get('failure_kind')!='truncated_output' or len(batch)==1:
                raise
            middle=len(batch)//2
            batches.extendleft(reversed([batch[:middle],batch[middle:]]))
            log({'audit':runner.audit},'llm_batch_split',stage='mapping',pairs=len(batch),child_pairs=[middle,len(batch)-middle])
            continue
        for decision in data['links']:
            r=requirements[decision['requirement_id']];element=index[decision['candidate_element_id']]
            refs=deepcopy(r['source']+element['evidence']+[ref for neighbor in candidate_neighbors(element,index) for ref in neighbor['evidence']])
            refs=list({(a['document_id'],a['start_line'],a['end_line'],a['quote']):a for a in refs}.values())
            links.append({**decision,'model_id':model['id'],'model_type':model['model_type'],'evidence':refs,'review_status':'Pending'})
    validate(LINKS,{'links':links})
    for r,candidates in tasks:
        _verify_links({'links':[link for link in links if link['requirement_id']==r['id']]},r,model,candidates,documents)
    return links


def map_requirements(state, embedder, runner=None, model_types=None):
    requirements = confirmed_requirements(state)
    if not requirements:
        raise ContractError("No confirmed requirements")
    normalizer = Normalizer(state["synonyms"])
    types = set(model_types or [m["model_type"] for m in state["models"]])
    # A user-reviewed applicability remains authoritative until invalidated.
    prior = {(a["requirement_id"], a["model_type"]): a for a in state["applicabilities"]
             if a["review_status"] == "Confirmed"}
    apps = analyze_applicability(requirements, types, state["documents"], runner)
    state["applicabilities"] = [a for a in state["applicabilities"] if a["model_type"] not in types] + [prior.get((a["requirement_id"], a["model_type"]), a) for a in apps]
    state["retrievals"] = [r for r in state["retrievals"] if r["model_type"] not in types]
    previous_links = {(l["requirement_id"], l["model_id"], l["candidate_element_id"]): l for l in state["mappings"] if l["review_status"] == "Confirmed"}
    state["mappings"] = [r for r in state["mappings"] if r["model_type"] not in types]
    for model in state["models"]:
        if model["model_type"] not in types:
            continue
        index = {e["id"]: e for e in model["elements"]}
        tasks=[]
        for r in requirements:
            if model["requirement_ids"] and r["id"] not in model["requirement_ids"]:
                continue
            candidates = retrieve(r, model, embedder, state["config"]["top_k"], state["config"]["threshold"], normalizer)
            state["retrievals"].append({"requirement_id": r["id"], "model_id": model["id"], "model_type": model["model_type"],
                "provider": embedder.name, "top_k": state["config"]["top_k"], "threshold": state["config"]["threshold"],
                "candidate_count": len(candidates), "total_elements": len(model["elements"]), "candidates": candidates})
            if not candidates:
                continue
            if runner:
                tasks.append((r,candidates))
                continue
            else:
                # Offline matching produces proposals, never fabricated LLM decisions.
                links = []
                for c in candidates:
                    e = index[c["element_id"]]
                    exact = any(normalizer.equal(e["name"], name, e["kind"]) for name in [r["action"], *r["business_objects"]] if name)
                    links.append({"requirement_id": r["id"], "model_id": model["id"], "model_type": model["model_type"],
                        "candidate_element_id": e["id"], "is_related": exact, "relation_type": "exact_name" if exact else "unjudged",
                        "reason": "离线名称相等候选，待人工确认" if exact else "仅检索相似，未进行语义判定",
                        "evidence": deepcopy(r["source"] + e["evidence"]), "confidence": 1. if exact else 0., "review_status": "Pending"})
            state["mappings"].extend(previous_links.get((l["requirement_id"], l["model_id"], l["candidate_element_id"]), l) for l in links)
        if runner and tasks:
            links=judge_mapping_tasks(tasks,model,state['documents'],runner)
            state['mappings'].extend(previous_links.get((l['requirement_id'],l['model_id'],l['candidate_element_id']),l) for l in links)
    log(state, "mapping_completed", model_types=sorted(types), mode="live" if runner else "offline-lexical")


def summarize_obligation_mappings(links):
    """Build read-only requirement summaries from separately reviewed links."""
    grouped = defaultdict(list)
    for link in links:
        grouped[link['requirement_id'], link['model_id'], link['candidate_element_id']].append(link)
    summaries = []
    for group in grouped.values():
        confirmed = [link for link in group if link['review_status']=='Confirmed']
        active = [link for link in group if link['review_status'] not in ('Rejected', 'Deferred')]
        positive = [link for link in active if link['is_related']]
        supported = any(link['is_related'] for link in confirmed)
        representative = (positive or confirmed or group)[0]
        summary = {k:deepcopy(v) for k,v in representative.items() if k not in ('projection_id','obligation_id')}
        summary.update(obligation_ids=[link['obligation_id'] for link in group],
                       is_related=bool(positive),
                       review_status='Confirmed' if supported or len(confirmed)==len(group) else 'Pending')
        summaries.append(summary)
    return summaries


def review_mapping(state, requirement_id, element_id, status, is_related=None, obligation_id=None):
    if status not in REVIEW or (is_related is not None and type(is_related) is not bool):
        raise ContractError("Invalid mapping review")
    def matches(link):
        return link["requirement_id"] == requirement_id and link["candidate_element_id"] == element_id

    obligation_links = [link for link in state.get('obligation_mappings',[]) if matches(link)]
    if obligation_id is not None:
        found = [link for link in obligation_links if link['obligation_id']==obligation_id]
    elif obligation_links:
        if len(obligation_links)>1:
            raise ContractError("请选择具体检查义务后确认此关联")
        found = obligation_links
    else:
        found = [link for link in state["mappings"] if matches(link) and not link.get('obligation_ids')]
    if len(found) != 1:
        raise ContractError("Unknown or ambiguous mapping")
    row = found[0]
    row["review_status"] = status
    if is_related is not None:
        row["is_related"] = is_related
    if obligation_links:
        state['mappings'] = [link for link in state['mappings'] if not matches(link)]
        state['mappings'].extend(summarize_obligation_mappings(obligation_links))
    state["checks_stale"] = True
    log(state, "mapping_review", requirement_id=requirement_id, element_id=element_id,
        obligation_id=row.get('obligation_id'), status=status)


def review_applicability(state, requirement_id, model_type, applicability):
    if applicability not in ("Applicable", "Not Applicable", "Uncertain"):
        raise ContractError("Invalid applicability")
    row = next((a for a in state["applicabilities"] if a["requirement_id"] == requirement_id and a["model_type"] == model_type), None)
    if row is None:
        raise ContractError("Unknown applicability pair")
    row.update(applicability=applicability, review_status="Confirmed")
    if state.get('obligations'):
        from .obligations import project_obligations
        regenerated={p['id']:p for p in project_obligations(state['obligations'],[model_type])}
        for p in state.get('obligation_applicabilities',[]):
            if p['requirement_id']==requirement_id and p['model_type']==model_type:
                proposed=regenerated.get(p['id'])
                if proposed:
                    p.update(proposed)
                p['decision_origin']='human_requirement_override'
                if applicability=='Applicable' and p['applicability']!='Not Applicable':
                    p['applicability']='Applicable'
                elif applicability!='Applicable' and p['applicability']!='Not Applicable':
                    p['applicability']=applicability
                if 'model_scopes' in p:
                    for model in state['models']:
                        declared=model['requirement_ids']
                        if model['model_type']!=model_type or declared and requirement_id not in declared:
                            continue
                        scope=next((s for s in p['model_scopes'] if s['model_id']==model['id']),None)
                        if scope is not None:
                            scope.update(scope={'Applicable':'Required','Uncertain':'Unknown','Not Applicable':'Outside'}[applicability],
                                         reason='人工确认的模型适用性')
    state["checks_stale"] = True
    log(state, "applicability_review", requirement_id=requirement_id, model_type=model_type, applicability=applicability)
