"""Five independent specialists, with deterministic graph/constraint rules.

Missing requires confirmed applicability, an approved expectation, full declared
scope, complete parsing, and either a declared closed vocabulary or targeted
semantic verification over an exhaustive relevant element inventory. Top-K
absence is never used as evidence of absence.
"""
import re
from collections import defaultdict, deque
from copy import deepcopy

from .contracts import (ContractError, MODEL_TYPES, SEMANTIC, SEMANTIC_DECISION, confirmed_requirements,
                        verify_sources, validate, sid, utc_now, all_steps)
from .mapping import Normalizer, concept_type, key
from .store import baseline_fingerprint, log
from .obligations import ANALYSIS_VERSION
from .vendor.quantity import parse_multiplicity, compare_intervals
from .vendor.model_client import ModelError

RULES = {
    "UseCaseDiagram": {"presence": "U1 Functional Coverage", "actor": "U2 Actor Consistency",
        "relation": "U4 Use Case Relationships", "forbidden": "U5 Reverse Traceability"},
    "ClassDiagram": {"presence": "D1 Business Class Coverage", "attribute": "D2 Attribute Consistency",
        "relation": "D3 Association Consistency", "multiplicity": "D4 Multiplicity", "constraint": "D5 Constraint Consistency",
        "forbidden": "D6 Reverse Traceability"},
    "SequenceDiagram": {"presence": "S1 Interaction Coverage", "actor": "S2 Message Responsibility",
        "order": "S3 Message Order", "guard": "S4 Fragment Guards", "atomic": "S5 Atomic Interaction",
        "path": "S6 Interaction Outcome", "forbidden": "S7 Reverse Traceability"},
    "ActivityDiagram": {"presence": "A1 Activity Coverage", "objects": "A2 Semantic Consistency",
        "order": "A3 Process Consistency", "path": "A4 Control/Object Flow", "guard": "A5 Decision/Exception Paths",
        "forbidden": "A6 Reverse Traceability"},
    "StateMachineDiagram": {"presence": "T1 State Coverage", "transition": "T2 Transition Coverage",
        "guard": "T3 Events and Guards", "order": "T4 State Consistency", "path": "T5 Lifecycle",
        "forbidden": "T6 Illegal Transition"}}


def reachable(source, target, edges, excluded=None):
    excluded = set(excluded or ())
    if source in excluded or target in excluded:
        return False
    pending, seen = deque([source]), set()
    graph = defaultdict(list)
    for edge in edges:
        p = edge["properties"]
        graph[p["source"]].append(p["target"])
    while pending:
        item = pending.popleft()
        if item in seen or item in excluded:
            continue
        if item == target:
            return True
        seen.add(item)
        pending.extend(graph[item])
    return False


def context_compatible(a, b):
    ac = {c["id"]: c for c in a["properties"].get("contexts", [])}
    bc = {c["id"]: c for c in b["properties"].get("contexts", [])}
    return all(ac[i]["branch"] == bc[i]["branch"] for i in ac.keys() & bc.keys())


def issue(requirement, model_type, rule, result, reason, elements=(), confidence=1., expectation_id=None,
          evidence=None, model_id=None, method="deterministic"):
    refs = deepcopy(evidence if evidence is not None else (requirement["source"] if requirement else []))
    for e in elements:
        refs.extend(deepcopy(e["evidence"]))
    refs = list({(r["document_id"], r["start_line"], r["end_line"], r["quote"]): r for r in refs}.values())
    ids = [e["id"] for e in elements]
    return {"issue_id": sid("ISSUE-", requirement["id"] if requirement else None, model_type, model_id, rule, expectation_id, ids),
        "requirement_id": requirement["id"] if requirement else None, "model_type": model_type,
        "model_id": model_id, "model_element_id": ids[0] if ids else None, "model_element_ids": ids,
        "check_rule": rule, "expectation_id": expectation_id, "result": result, "reasoning": reason,
        "evidence": refs, "confidence": confidence, "review_status": "Pending", "method": method}


class Specialist:
    model_type = None
    primary_kind = None

    def __init__(self, state, runner=None):
        self.state, self.runner = state, runner
        self.normalizer = Normalizer(state["synonyms"])
        self.models = [m for m in state["models"] if m["model_type"] == self.model_type]
        self.requirements = confirmed_requirements(state)
        self.elements = [e for m in self.models for e in m["elements"]]
        self.index = {e["id"]: e for e in self.elements}
        self.element_model = {e["id"]: m["id"] for m in self.models for e in m["elements"]}
        self.output, self.errors = [], []

    def scoped_models(self, requirement):
        return [m for m in self.models if not m["requirement_ids"] or requirement["id"] in m["requirement_ids"]]

    def applicable(self, requirement):
        return next((a for a in self.state["applicabilities"] if a["requirement_id"] == requirement["id"] and a["model_type"] == self.model_type), None)

    def select(self, selector, elements=None):
        if not selector["name"]:
            return []
        kind = selector["kind"].strip().casefold()
        return [e for e in (elements if elements is not None else self.elements)
                if (not kind or e["kind"] == kind) and (self.normalizer.equal(e["name"], selector["name"], kind or e["kind"])
                    or (e["kind"] == "transition" and any(self.normalizer.equal(e["properties"].get(p, ""), selector["name"], "action") for p in ("event", "effect"))))]

    def add(self, r, exp, result, reason, elements=(), confidence=1., method="deterministic",
            evidence=None, repair_target=None):
        row = issue(r, self.model_type, RULES[self.model_type].get(exp["rule"], exp["rule"]),
                    result, reason, elements, confidence, exp["id"], evidence, method=method)
        models = self.scoped_models(r)
        if repair_target is not None and len(models)==1:
            row.update(model_id=models[0]['id'], repair_target=repair_target)
        self.output.append(row)

    def selector_key(self, selector):
        kind = selector['kind'].strip().casefold()
        if kind == 'business_class':
            kind = 'class'
        return [kind, key(self.normalizer.normalize(selector['name'],kind))]

    def absence_allowed(self, r, exp):
        models = self.scoped_models(r)
        app = self.applicable(r)
        return bool(models and all(m["complete"] and m["scope_complete"] for m in models) and app and
            app["applicability"] == "Applicable" and app["review_status"] == "Confirmed" and
            exp["review_status"] == "Confirmed")

    def missing(self, r, exp, reason, context=(), missing_selector=None):
        if not self.absence_allowed(r, exp):
            self.add(r, exp, "Uncertain", reason + "；适用性、模型范围或解析完整性尚未确认", context, .3)
        elif self.state["config"].get("closed_vocabulary", False):
            repair_target = None
            if missing_selector and missing_selector['kind']:
                repair_target = ['element', self.selector_key(missing_selector), key(exp['context'])]
            elif exp['rule']=='attribute':
                repair_target = ['attribute', self.selector_key(exp['subject']), self.selector_key(exp['target'])]
            self.add(r, exp, "Missing", reason + "；依据已确认约束及完整模型（封闭术语表假设）", context, .95,
                     repair_target=repair_target)
        elif self.runner:
            self.semantic(r, exp, list(context), absence=True)
        else:
            self.add(r, exp, "Uncertain", reason + "；名称未命中不证明语义缺失，需定向语义核查", context, .3)

    def semantic(self, r, exp, context, absence=False):
        if any(o['requirement_id']==r['id'] and o.get('expectation') and o['expectation']['id']==exp['id']
               for o in self.state.get('obligations',[])):
            self.add(r,exp,'Uncertain','此项约束交由细粒度义务执行定向语义及完整范围核查',context,.2)
            return
        if not self.runner:
            self.add(r, exp, "Uncertain", "此约束需定向语义判断，离线模式未调用 LLM", context, 0.)
            return
        models = self.scoped_models(r)
        elements = [e for m in models for e in m["elements"]]
        # This is a single checker rule, not an all-document/all-diagram prompt.
        # Absence has an exhaustive per-type inventory; positive semantic checks
        # receive the mapped neighborhood and all relevant relation structure.
        if absence:
            context = elements
        else:
            neighbor_ids = {e["properties"].get(k) for e in context for k in ("source", "target", "owner")}
            neighbor_ids |= {c["id"] for e in context for c in e["properties"].get("contexts", [])}
            context = list({e["id"]: e for e in context + [self.index[i] for i in neighbor_ids if i in self.index]}.values())
        anchors = r["source"] + exp["evidence"] + [a for e in context for a in e["evidence"]]
        anchors = list({(a['document_id'],a['start_line'],a['end_line'],a['quote']):a for a in anchors}.values())
        catalog = {f'E{i+1:03d}':deepcopy(a) for i,a in enumerate(anchors)}
        resolved = {}
        def verify(data):
            verify_sources(data["evidence"], self.state["documents"], {a["document_id"] for a in anchors})
            for ref in data["evidence"]:
                if not any(ref["document_id"] == a["document_id"] and a["start_line"] <= ref["start_line"] <= ref["end_line"] <= a["end_line"] for a in anchors):
                    raise ContractError("Semantic evidence is outside the current rule context")
            if data["result"] == "Missing" and (not absence or not self.absence_allowed(r, exp)):
                log(self.state,'semantic_verdict_limited',expectation_id=exp['id'],proposed_result='Missing',
                    proposed_confidence=data['confidence'],reason='scope_or_applicability_not_confirmed')
                data['result']='Uncertain';data['confidence']=min(data['confidence'],.3)
                data['reasoning']='模型提出遗漏，但尚未满足完整范围和适用性确认等判定前提，保留为待核查。'+data['reasoning']
            if data["result"] == "Unsupported" and not self.state["config"].get("baseline_complete", False):
                log(self.state,'semantic_verdict_limited',expectation_id=exp['id'],proposed_result='Unsupported',
                    proposed_confidence=data['confidence'],reason='requirement_baseline_not_declared_complete')
                data['result']='Uncertain';data['confidence']=min(data['confidence'],.3)
                data['reasoning']='需求基准尚未声明完整，不能判定无需求依据，保留为待核查。'+data['reasoning']
            if data["result"] in ("Conflict", "Consistent", "Unsupported") and not any(a["document_id"] in {m["id"] for m in models} for a in data["evidence"]):
                raise ContractError("Semantic judgment requires model evidence")
        def verify_decision(decision):
            ids=decision['evidence_ids']
            if len(set(ids))!=len(ids) or any(i not in catalog for i in ids):
                raise ContractError('Semantic evidence IDs must be unique members of the current evidence catalog')
            data={k:deepcopy(decision[k]) for k in ('result','reasoning','confidence')}
            data['evidence']=[deepcopy(catalog[i]) for i in ids]
            validate(SEMANTIC,data)
            verify(data)
            resolved.clear();resolved.update(data)
        try:
            context_ids={e['id'] for e in context}
            self.runner.run("check_" + self.model_type, {
                "requirement": {k:deepcopy(v) for k,v in r.items() if k not in ('source','expectations')},
                "expectation": {k:deepcopy(v) for k,v in exp.items() if k!='evidence'},
                "elements": [{k:deepcopy(v) for k,v in e.items() if k!='evidence'} for e in context],
                "evidence_catalog": [{'id':ident,**ref} for ident,ref in catalog.items()],
                "mappings": [{k:deepcopy(v) for k,v in l.items() if k!='evidence'} for l in self.state['mappings']
                    if l['requirement_id']==r['id'] and l['model_type']==self.model_type and l['candidate_element_id'] in context_ids],
                "exhaustive_inventory": absence, "scope_complete": all(m["scope_complete"] for m in models),
                "ucs": [u for u in self.state["use_cases"] if r["id"] in u["requirement_ids"] and u["review_status"] == "Confirmed"] if not self.state["artifacts_stale"] else []}, SEMANTIC_DECISION, verify_decision)
            data=resolved
            result = data["result"] if data["confidence"] >= .7 else "Uncertain"
            self.add(r, exp, result, data["reasoning"], (), data["confidence"], "llm-targeted", data["evidence"])
        except (ContractError, ModelError):
            self.errors.append({"stage": "semantic_check", "expectation_id": exp["id"]})
            self.add(r, exp, "Uncertain", "定向语义核查失败，已记录失败阶段", context, 0.)

    def evaluate(self, r, exp):
        models = self.scoped_models(r)
        elements = [e for m in models for e in m["elements"]]
        a = self.select(exp["subject"], elements)
        b = self.select(exp["target"], elements)
        rule = exp["rule"]
        if rule not in RULES[self.model_type]:
            self.add(r, exp, "Uncertain", "该规则不属于此类图的表达职责", confidence=0.)
            return
        if rule == "presence":
            if a:
                self.add(r, exp, "Consistent", "已找到与确认术语一致的模型元素（仅验证本项覆盖）", a)
            else:
                self.missing(r, exp, "未找到所需模型元素：" + exp["subject"]["name"], missing_selector=exp["subject"])
        elif rule == "forbidden":
            if a:
                self.add(r, exp, "Conflict", "模型包含需求明确禁止的内容", a)
            else:
                self.add(r, exp, "Uncertain", "未发现禁止名称；未证明语义上不存在等价行为", confidence=.3)
        elif not a:
            self.missing(r, exp, "无法定位规则的主体：" + exp["subject"]["name"], missing_selector=exp["subject"])
        elif rule == "attribute":
            attributes = [e for e in elements if e["kind"] == "attribute" and e["properties"].get("owner") in {x["id"] for x in a}
                          and self.normalizer.equal(e["name"], exp["target"]["name"], "attribute")]
            if not attributes:
                self.missing(r, exp, "业务类缺少必要属性：" + exp["target"]["name"], a)
            elif "|" in exp["value"] and not all(self.normalizer.equal(e["properties"].get("type", ""), exp["value"], "datatype") for e in attributes):
                self.add(r, exp, "Uncertain", "属性归属已验证，类型字段中的多个取值需分别核对。", attributes, .3)
            elif exp["value"] and any(not e["properties"].get("type") for e in attributes):
                self.add(r, exp, "Uncertain", "属性未标明类型，无法核对类型约束", attributes, .3)
            elif exp["value"] and not all(self.normalizer.equal(e["properties"].get("type", ""), exp["value"], "datatype") for e in attributes):
                self.add(r, exp, "Conflict", "属性类型与确认的业务类型不一致", attributes)
            else:
                self.add(r, exp, "Consistent", "已体现需求属性", attributes)
        elif rule in ("relation", "actor", "multiplicity", "transition"):
            self.relation_rule(r, exp, a, b, elements)
        elif rule == "order":
            self.order_rule(r, exp, a, b, elements)
        elif rule == "path":
            edges = [e for e in elements if e["kind"] in {"control_flow", "object_flow", "transition"}]
            if not b:
                self.missing(r, exp, "路径缺少结果节点：" + exp["target"]["name"], a, exp["target"])
            elif any(reachable(x["id"], y["id"], edges) for x in a for y in b):
                # Reachability verifies existence only, never all-path execution.
                self.add(r, exp, "Consistent", "存在所需可达路径（不证明所有路径均执行）", a+b)
            else:
                self.missing(r, exp, "起点和结果节点之间不存在所需路径", a+b)
        elif rule == "guard":
            values = []
            for e in a:
                props = e["properties"]
                values.append(props.get("guard", ""))
                values.extend(c.get("guard", "") for c in props.get("contexts", []))
                values.extend(x["properties"].get("guard", "") for x in elements if x["kind"] == "control_flow" and x["properties"].get("source") == e["id"])
            if any(self.normalizer.equal(v, exp["value"], "guard") for v in values):
                self.add(r, exp, "Consistent", "存在所需分支条件", a)
            else:
                self.missing(r, exp, "未找到所需 Guard：" + exp["value"], a)
        elif rule == "objects":
            expected = {key(self.normalizer.normalize(s.strip(), "business_object")) for s in exp["value"].split(',') if s.strip()}
            actual = {key(self.normalizer.normalize(s, "business_object")) for e in a for p in ("inputs", "outputs") for s in e["properties"].get(p, [])}
            if expected <= actual:
                self.add(r, exp, "Consistent", "活动的显式输入/输出对象覆盖确认对象", a)
            else:
                self.semantic(r, exp, a)
        elif rule == "atomic":
            if not b:
                self.missing(r, exp, "缺少原子操作内的结果交互", a, exp["target"])
            else:
                if not any(self.element_model[x["id"]] == self.element_model[y["id"]] for x in a for y in b):
                    self.add(r, exp, "Uncertain", "两个交互位于不同顺序图，不能据此证明或否定共同原子片段", a+b, .3)
                    return
                common = {c["id"] for e in a for c in e["properties"].get("contexts", [])} & {c["id"] for e in b for c in e["properties"].get("contexts", [])}
                critical = [self.index[x] for x in common if self.index[x]["properties"].get("subtype") == "critical"]
                if critical:
                    self.add(r, exp, "Consistent", "最终检查与写入处于共同 critical 原子片段", a+b+critical)
                elif self.absence_allowed(r, exp):
                    self.add(r, exp, "Conflict", "最终检查与写入未处于共同 critical 原子片段；需防止检查与写入之间竞争", a+b)
                else:
                    self.add(r, exp, "Uncertain", "未定位共同原子片段，当前解析/范围尚不完整", a+b, .3)
        elif rule == "constraint":
            self.constraint_rule(r, exp, a, elements)

    def relation_rule(self, r, exp, a, b, elements):
        if exp["rule"] == "actor" and self.model_type == "SequenceDiagram":
            lookup = {e["id"]: e for e in elements}
            endpoints = [lookup.get(e["properties"].get(exp["value"] or "source")) for e in a]
            if any(e and self.normalizer.equal(e["name"], exp["target"]["name"], "actor") for e in endpoints):
                self.add(r, exp, "Consistent", "消息的发送者/接收者符合需求职责", a)
            elif endpoints and all(endpoints):
                self.add(r, exp, "Conflict", "消息的发送者/接收者与确认职责不一致", a + [e for e in endpoints if e])
            else:
                self.add(r, exp, "Uncertain", "消息端点不完整", a, .2)
            return
        if not b:
            self.missing(r, exp, "缺少关系的目标元素：" + exp["target"]["name"], a, exp["target"])
            return
        left, right = {e["id"] for e in a}, {e["id"] for e in b}
        relations = []
        for e in elements:
            if exp["rule"] == "actor" and e["kind"] != "association":
                continue
            if exp["rule"] == "transition" and e["kind"] != "transition":
                continue
            if exp["rule"] == "multiplicity" and e["kind"] not in {"association", "composition", "aggregation"}:
                continue
            p = e["properties"]
            direct = p.get("source") in left and p.get("target") in right
            reverse = p.get("target") in left and p.get("source") in right
            if exp["rule"] in ("actor", "multiplicity") or (exp["rule"] == "relation" and exp["value"] in ("", "association")):
                match = direct or reverse
            elif exp["rule"] == "relation" and exp["value"] == "generalization" and "specific" in p:
                match = p["specific"] in left and p["general"] in right
            else:
                match = direct
            if match and (exp["rule"] in ("actor", "multiplicity") or not exp["value"] or exp["rule"] == "transition" or e["kind"] == exp["value"]):
                relations.append(e)
        if not relations:
            self.missing(r, exp, "缺少所需关联/状态转换", a+b)
        elif exp["rule"] == "multiplicity":
            if exp["context"] or left & right or len(relations) != 1:
                self.add(r, exp, "Uncertain", "多重性的适用条件或关联端角色需要进一步确认。", relations, .3)
                return
            expected = parse_multiplicity(exp["value"])
            comparisons = []
            for relation in relations:
                # Count at the physical TARGET-class end = number of target
                # objects associated with one source object; never swap by arrow.
                ends = relation["properties"].get("ends", [])
                end = next((x for x in ends if x["class_id"] in right), None)
                comparisons.append(compare_intervals(expected, end["multiplicity"] if end else parse_multiplicity(None)))
            known = [c for c in comparisons if c["status"] != "unknown"]
            if len(known) != len(comparisons):
                self.add(r, exp, "Uncertain", "多重性未完整标明，不能补造数量", relations, .3)
            elif all(c["status"] == "equal" for c in known):
                self.add(r, exp, "Consistent", "每个主体关联的目标对象数量区间符合需求", relations)
            else:
                self.add(r, exp, "Conflict", "目标关联端多重性不符：" + "; ".join(c["reason"] for c in known), relations,
                         repair_target=['multiplicity', self.selector_key(exp['subject']), self.selector_key(exp['target']),
                                        [expected['lower'],expected['upper']], sorted(e['id'] for e in relations)])
        elif exp["rule"] == "transition":
            event_matches = [e for e in relations if not exp["value"] or self.normalizer.equal(
                e["properties"].get("event", ""), exp["value"], "action")]
            if not event_matches:
                self.add(r, exp, "Conflict", "转换存在，但 Event 与确认业务动作不一致", relations)
                return
            reachable_matches = []
            for model in self.scoped_models(r):
                starts = [e["id"] for e in model["elements"] if e["kind"] == "initial"]
                edges = [e for e in model["elements"] if e["kind"] == "transition"]
                reachable_matches.extend(e for e in event_matches if self.element_model[e["id"]] == model["id"]
                                         and any(reachable(start, e["properties"]["source"], edges)
                                                 for start in starts))
            if reachable_matches:
                self.add(r, exp, "Consistent", "存在可达的所需状态转换", reachable_matches)
            else:
                self.add(r, exp, "Uncertain", "找到所需转换，但它的源状态无法从初始状态到达", event_matches, .3)
        else:
            self.add(r, exp, "Consistent", "所需参与关联/有向业务关系存在", relations)

    def order_rule(self, r, exp, a, b, elements):
        if not b:
            self.missing(r, exp, "顺序约束缺少后续操作：" + exp["target"]["name"], a, exp["target"])
            return
        if self.model_type == "SequenceDiagram":
            pairs = [(x, y) for x in a for y in b if self.element_model[x["id"]] == self.element_model[y["id"]] and context_compatible(x, y)]
            if exp["context"]:
                pairs = [(x, y) for x, y in pairs if any(self.normalizer.equal(c["guard"], exp["context"], "guard") for c in y["properties"].get("contexts", []))]
            # An operation in only one alternative does not precede a target
            # outside the alternative on every execution path.
            def guaranteed(x, y):
                yc = {c["id"]: c["branch"] for c in y["properties"].get("contexts", [])}
                xc = x["properties"].get("contexts", [])
                for c in xc:
                    frag = self.index[c["id"]]["properties"]["subtype"]
                    if frag in ("alt", "opt", "loop") and yc.get(c["id"]) != c["branch"]:
                        return False
                return x["properties"].get("order", 0) < y["properties"].get("order", 0)
            if pairs and all(any(guaranteed(x, target) for x, y in pairs if y["id"] == target["id"]) for target in b):
                self.add(r, exp, "Consistent", "同一可执行分支上，必要交互先于后续操作", a+b)
            elif any(x["properties"].get("order", 0) > y["properties"].get("order", 0) for x, y in pairs):
                self.add(r, exp, "Conflict", "同一分支上的消息次序违反先后约束", a+b)
            else:
                self.add(r, exp, "Uncertain", "未证明前置消息在后续操作的每条适用分支上执行", a+b, .3)
        else:
            edge_kinds = {"control_flow", "object_flow"} if self.model_type == "ActivityDiagram" else {"transition"}
            edges = [e for e in elements if e["kind"] in edge_kinds]
            # State action order lives on transitions; turn transitions into an
            # edge-line graph rather than comparing source-file line numbers.
            if self.model_type == "StateMachineDiagram":
                graph_edges = [{"properties": {"source": x["id"], "target": y["id"]}} for x in edges for y in edges
                               if x["properties"]["target"] == y["properties"]["source"]]
                edges_for_order = graph_edges
                roots = [e["id"] for e in edges if self.index[e["properties"]["source"]]["kind"] == "initial"]
            else:
                edges_for_order = edges
                roots = [e["id"] for e in elements if e["kind"] == "initial"]
            forward = any(reachable(x["id"], y["id"], edges_for_order) for x in a for y in b)
            reverse = any(reachable(y["id"], x["id"], edges_for_order) for x in a for y in b)
            bypass = any(reachable(root, y["id"], edges_for_order, {x["id"] for x in a}) for root in roots for y in b)
            if forward and not reverse and roots and not bypass:
                self.add(r, exp, "Consistent", "前置操作支配后续操作，且未发现反向执行路径", a+b)
            elif reverse and not forward:
                self.add(r, exp, "Conflict", "模型路径上只能先执行后续动作，再执行前置动作", a+b)
            else:
                self.add(r, exp, "Uncertain", "存在分支/环路/旁路，不能从可达性证明必然的先后顺序", a+b, .3)

    def constraint_rule(self, r, exp, a, elements):
        # Deliberately narrow, executable numeric contract; no eval or invented SMT.
        # Expected form: AttributeName >= 0, <= 10, == 1 ...
        match = re.fullmatch(r'([\w\u0080-\uffff]+)\s*(>=|<=|==|>|<)\s*(-?\d+(?:\.\d+)?)', exp["value"])
        constraints = [e for e in elements if e["kind"] == "constraint" and e["properties"].get("target") in {x["id"] for x in a}]
        if match:
            actual = []
            for e in constraints:
                clean = re.sub(r'^note.*?:', '', e["name"]).strip()
                other = re.fullmatch(r'([\w\u0080-\uffff]+)\s*(>=|<=|==|>|<)\s*(-?\d+(?:\.\d+)?)', clean)
                if other and key(other[1]) == key(match[1]):
                    actual.append((e, other))
            if actual:
                same = [e for e, m in actual if m[2] == match[2] and float(m[3]) == float(match[3])]
                if same:
                    self.add(r, exp, "Consistent", "显式数值约束相同", same)
                    return
        self.semantic(r, exp, a+constraints)

    def structure(self):
        for model in self.models:
            if not model["complete"]:
                self.output.append(issue(None, self.model_type, "Parser Completeness", "Uncertain",
                    "存在未解析语法；相关缺失结论受限。" + "; ".join(d["message"] for d in model["diagnostics"]),
                    confidence=0., model_id=model["id"]))

    def reverse(self):
        for model in self.models:
            for e in model["elements"]:
                if e["kind"] not in self.primary_kind:
                    continue
                links = [l for l in self.state["mappings"] if l["candidate_element_id"] == e["id"] and l["is_related"]
                         and l["review_status"] == "Confirmed" and l["requirement_id"] in {r["id"] for r in self.requirements}]
                # Exact approved expectation also provides deterministic provenance.
                anchors = [r for r in self.requirements for exp in r["expectations"] if exp["review_status"] == "Confirmed"
                           and exp["model_type"] == self.model_type and exp["rule"] != "forbidden" and
                           any(e in self.select(s, model["elements"]) for s in (exp["subject"], exp["target"]))]
                if links or anchors:
                    continue
                scoped_requirements = [r for r in self.requirements if not model["requirement_ids"] or r["id"] in model["requirement_ids"]]
                negative = {l["requirement_id"] for l in self.state["mappings"] if l["candidate_element_id"] == e["id"]
                            and not l["is_related"] and l["review_status"] == "Confirmed"}
                exhaustive = self.state["config"].get("baseline_complete", False) and model["complete"] and scoped_requirements
                if exhaustive and {r["id"] for r in scoped_requirements} <= negative:
                    self.output.append(issue(None, self.model_type, "Reverse Traceability", "Unsupported",
                        "完整需求范围内，每条需求与此元素的无关联结论均经人工确认", [e], .95,
                        evidence=[a for r in scoped_requirements for a in r["source"]], model_id=model["id"]))
                    continue
                if exhaustive and self.runner:
                    # Per-element reverse checking is independent of Top-K.
                    anchors = [a for r in scoped_requirements for a in r["source"]] + e["evidence"]
                    def verify_reverse(data):
                        verify_sources(data["evidence"], self.state["documents"], {a["document_id"] for a in anchors})
                        for ref in data["evidence"]:
                            if not any(ref["document_id"] == a["document_id"] and a["start_line"] <= ref["start_line"] <= ref["end_line"] <= a["end_line"] for a in anchors):
                                raise ContractError("Reverse evidence outside task anchors")
                        if data["result"] == "Missing":
                            raise ContractError("Reverse provenance checking cannot prove a missing model element")
                        if not any(a["document_id"] == model["id"] for a in data["evidence"]):
                            raise ContractError("Reverse check needs model evidence")
                    try:
                        decision = self.runner.run("reverse_" + self.model_type,
                            {"element": e, "requirements": scoped_requirements, "baseline_complete": True}, SEMANTIC, verify_reverse)
                        result = decision["result"] if decision["confidence"] >= .7 else "Uncertain"
                        self.output.append(issue(None, self.model_type, "Reverse Traceability", result,
                            decision["reasoning"], [e], decision["confidence"], evidence=decision["evidence"],
                            model_id=model["id"], method="llm-targeted"))
                        continue
                    except (ContractError, ModelError):
                        self.errors.append({"stage": "reverse_check", "element_id": e["id"]})
                self.output.append(issue(None, self.model_type, "Reverse Traceability", "Uncertain",
                    "该模型元素尚无已确认的需求关联", [e], .2, model_id=model["id"]))

    def run(self):
        self.structure()
        for r in self.requirements:
            app = self.applicable(r)
            if app and app["applicability"] == "Not Applicable" and app["review_status"] == "Confirmed":
                continue
            expectations = [e for e in r["expectations"] if e["model_type"] == self.model_type and e["review_status"] == "Confirmed"]
            if not self.scoped_models(r):
                continue
            if not expectations:
                if any(o['requirement_id']==r['id'] for o in self.state.get('obligations',[])):
                    continue
                # Targeted semantic coverage with confirmed mappings only.
                links = [l for l in self.state["mappings"] if l["requirement_id"] == r["id"] and l["model_type"] == self.model_type and l["is_related"]]
                context = [self.index[l["candidate_element_id"]] for l in links if l["candidate_element_id"] in self.index]
                exp = {"id": "SEM-" + r["id"], "rule": "presence", "evidence": r["source"], "review_status": "Pending",
                       "subject": {"kind": "", "name": r["action"] or r["text"]}, "target": {"kind": "", "name": ""},
                       "value": "", "context": "", "model_type": self.model_type}
                if self.runner and context:
                    self.semantic(r, exp, context)
                else:
                    self.add(r, exp, "Uncertain", "缺少已确认的可执行约束或语义映射，无法确定覆盖", context, .2)
            for exp in expectations:
                self.evaluate(r, exp)
        self.reverse()
        return self.output


class UseCaseChecker(Specialist):
    model_type, primary_kind = "UseCaseDiagram", {"usecase"}

    def structure(self):
        super().structure()
        for e in self.elements:
            if e["kind"] in ("include", "extend", "generalization"):
                p = e["properties"]
                a, b = self.index.get(p.get("source")), self.index.get(p.get("target"))
                invalid = not a or not b or (e["kind"] in ("include", "extend") and (a["kind"] != "usecase" or b["kind"] != "usecase")) or (a and b and e["kind"] == "generalization" and a["kind"] != b["kind"])
                if invalid:
                    self.output.append(issue(None, self.model_type, "U4 Relationship End Types", "Conflict", "关系端点类型违反用例图结构规则", [e]))


class ClassChecker(Specialist):
    model_type, primary_kind = "ClassDiagram", {"class", "entity", "operation"}

    def select(self, selector, elements=None):
        if selector["kind"] == "business_class":
            return [e for e in (elements if elements is not None else self.elements)
                    if e["kind"] in {"class", "entity", "interface", "datatype"}
                    and self.normalizer.equal(e["name"], selector["name"], "business_object")]
        return super().select(selector, elements)

    def run(self):
        super().run()
        for business_object in self.state["business_objects"]:
            if business_object["review_status"] != "Confirmed":
                continue
            requirement = next((r for r in self.requirements if r["id"] in business_object["requirement_ids"]), None)
            if not requirement:
                continue
            # Human-reviewed objects are part of the baseline, not UI-only data.
            # Their checks carry the object's full source evidence as well.
            source_requirement = {**requirement, "source": business_object["evidence"]}
            base = {"model_type": self.model_type, "subject": {"kind":"business_class", "name":business_object["name"]},
                    "target": {"kind":"", "name":""}, "value":"", "context":"",
                    "evidence":business_object["evidence"], "review_status":"Confirmed"}
            expectations = [{**base, "id":sid("OBJ-COVERAGE-",business_object["id"]), "rule":"presence"}]
            for attribute in business_object["attributes"]:
                name, _, value_type = attribute.partition(':')
                expectations.append({**base, "id":sid("OBJ-ATTR-",business_object["id"],attribute), "rule":"attribute",
                    "target":{"kind":"attribute","name":name.strip()}, "value":value_type.strip()})
            for relation in business_object["relationships"]:
                target = {"kind":"business_class", "name":relation["target"]}
                if relation["relation"] in {"association","composition","aggregation","generalization"}:
                    expectations.append({**base, "id":sid("OBJ-REL-",business_object["id"],relation), "rule":"relation",
                        "target":target, "value":relation["relation"], "evidence":relation["evidence"]})
                if relation["multiplicity"]:
                    expectations.append({**base, "id":sid("OBJ-COUNT-",business_object["id"],relation), "rule":"multiplicity",
                        "target":target, "value":relation["multiplicity"], "evidence":relation["evidence"]})
            for constraint in business_object["constraints"]:
                expectations.append({**base, "id":sid("OBJ-CONSTRAINT-",business_object["id"],constraint),
                    "rule":"constraint", "value":constraint})
            app = self.applicable(requirement)
            if app and app["review_status"] == "Confirmed" and app["applicability"] == "Not Applicable":
                continue
            for exp in expectations:
                self.evaluate(source_requirement, exp)
        return self.output

    def structure(self):
        super().structure()
        for e in self.elements:
            if any(end["multiplicity"].get("status") == "invalid" for end in e["properties"].get("ends", [])):
                self.output.append(issue(None, self.model_type, "D4 Invalid Multiplicity", "Conflict", "关联端包含非法的数量区间", [e]))


class SequenceChecker(Specialist):
    model_type, primary_kind = "SequenceDiagram", {"message"}


class ActivityChecker(Specialist):
    model_type, primary_kind = "ActivityDiagram", {"action"}

    def run(self):
        super().run()
        if self.state["artifacts_stale"]:
            return self.output
        for u in self.state["use_cases"]:
            if u["review_status"] != "Confirmed":
                continue
            objects = {key(self.normalizer.normalize(s, "business_object")) for step in all_steps(u) for s in step["business_objects"]}
            reqs = [r for r in self.requirements if r["id"] in u["requirement_ids"]]
            if not reqs:
                continue
            for e in self.elements:
                if e["kind"] != "action":
                    continue
                steps = [s for s in all_steps(u) if self.normalizer.equal(s["action"], e["name"], "action")]
                if not steps:
                    continue
                actual = {key(self.normalizer.normalize(s, "business_object")) for p in ("inputs", "outputs") for s in e["properties"].get(p, [])}
                if actual - objects:
                    self.output.append(issue(reqs[0], self.model_type, "A2 Semantic Consistency", "Uncertain",
                        "活动使用了相关 UCS 三类流程中尚未声明的对象；需核对对象/规约是否完整", [e], .5))
            # UCS order is checked only for explicit previous-step dependencies,
            # not for unrelated actions in alternative/exception branches.
            steps = {s["id"]: s for s in all_steps(u)}
            for step in steps.values():
                previous = steps.get(step["previous_step"])
                if not previous or not set(previous["business_objects"]) & set(step["business_objects"]):
                    continue
                exp = {"id": sid("UCS-ORDER-", u["id"], step["id"]), "rule": "order", "model_type": self.model_type,
                    "subject": {"kind": "action", "name": previous["action"]}, "target": {"kind": "action", "name": step["action"]},
                    "value": "", "context": "", "evidence": step["evidence"], "review_status": "Pending"}
                a, b = self.select(exp["subject"]), self.select(exp["target"])
                if a and b:
                    self.order_rule(reqs[0], exp, a, b, self.elements)
        return self.output


class StateMachineChecker(Specialist):
    model_type, primary_kind = "StateMachineDiagram", {"transition"}

    def run(self):
        super().run()
        for business_object in self.state["business_objects"]:
            if business_object["review_status"] != "Confirmed":
                continue
            requirement = next((r for r in self.requirements if r["id"] in business_object["requirement_ids"]), None)
            if not requirement:
                continue
            app = self.applicable(requirement)
            if app and app["review_status"] == "Confirmed" and app["applicability"] == "Not Applicable":
                continue
            for state_name in business_object["states"]:
                exp = {"id":sid("OBJ-STATE-",business_object["id"],state_name), "rule":"presence", "model_type":self.model_type,
                    "subject":{"kind":"state","name":state_name}, "target":{"kind":"","name":""},
                    "value":"", "context":"", "evidence":business_object["evidence"], "review_status":"Confirmed"}
                self.evaluate({**requirement,"source":business_object["evidence"]}, exp)
        if self.state["artifacts_stale"]:
            return self.output
        actions = [(u, s) for u in self.state["use_cases"] if u["review_status"] == "Confirmed" for s in all_steps(u)]
        for e in self.elements:
            if e["kind"] != "transition":
                continue
            p = e["properties"]
            name = p.get("event") or p.get("effect")
            related = [(u, s) for u, s in actions if self.normalizer.equal(s["action"], name, "action")]
            if name and not related:
                self.output.append(issue(None, self.model_type, "T4 State Consistency", "Uncertain",
                    "状态转换动作未能在 UCS 三类流程中精确对应；需语义核对", [e], .3))
        for u in self.state["use_cases"]:
            if u["review_status"] != "Confirmed":
                continue
            requirements = [r for r in self.requirements if r["id"] in u["requirement_ids"]]
            if not requirements:
                continue
            steps = {s["id"]: s for s in all_steps(u)}
            for step in steps.values():
                previous = steps.get(step["previous_step"])
                if not previous:
                    continue
                exp = {"id": sid("UCS-STATE-ORDER-", u["id"], step["id"]), "rule": "order", "model_type": self.model_type,
                    "subject": {"kind": "transition", "name": previous["action"]}, "target": {"kind": "transition", "name": step["action"]},
                    "value": "", "context": "", "evidence": step["evidence"], "review_status": "Pending"}
                a, b = self.select(exp["subject"]), self.select(exp["target"])
                if a and b:
                    self.order_rule(requirements[0], exp, a, b, self.elements)
        return self.output


CHECKERS = {c.model_type: c for c in (UseCaseChecker, ClassChecker, SequenceChecker, ActivityChecker, StateMachineChecker)}


def check_project(state, runner=None, model_types=None):
    types = set(model_types or [m["model_type"] for m in state["models"]])
    if not types or not types <= set(MODEL_TYPES):
        raise ContractError("Import supported UML models before checking")
    if not confirmed_requirements(state):
        raise ContractError("Confirm the requirement baseline before checking")
    output, errors = [], []
    for mt in MODEL_TYPES:
        if mt in types:
            checker = CHECKERS[mt](state, runner)
            output.extend(checker.run())
            errors.extend(checker.errors)
    state["issues"] = [i for i in state["issues"] if i["model_type"] not in types] + output
    if state.get('obligations'):
        from .obligation_checks import check_obligations, aggregate_obligations
        additional,failures=check_obligations(state,runner,types)
        replaced={(i['expectation_id'],i['model_type']) for i in additional}
        state['issues']=[i for i in state['issues'] if (i['expectation_id'],i['model_type']) not in replaced]+additional
        errors.extend(failures);aggregate_obligations(state,types)
        output=[i for i in state['issues'] if i['model_type'] in types]
    state["dirty_model_types"] = sorted(set(state["dirty_model_types"]) - types)
    state["checks_stale"] = bool(state["dirty_model_types"])
    run = {"id": sid("RUN-", utc_now(), baseline_fingerprint(state)), "time": utc_now(),
           "mode": "live" if runner else "offline-deterministic", "model_types": sorted(types),
           "baseline_fingerprint": baseline_fingerprint(state), "model_fingerprint": sid("MODELS-", state["models"]),
           "status": "partial" if errors else "completed", "failures": errors,
           "count": len(output), "artifacts_stale": state["artifacts_stale"]}
    state["runs"].append(run)
    if state.get('obligations'):
        run.update(analysis_version=ANALYSIS_VERSION,obligation_count=len(state['obligations']),
            projected_obligations=sum(p['model_type'] in types and p['applicability']=='Applicable' for p in state['obligation_applicabilities']),
            deferred_full_reviews=sum(i.get('review_deferred')=='exhaustive_call_budget' for i in output))
    log(state, "checks_completed", run_id=run["id"], status=run["status"], count=len(output))
    return output
