"""Evidence-bound business scope for each uploaded model file."""
from collections import deque
import re

from .contracts import ContractError, STRING, STRINGS, TEXT, arr, obj, verify_sources
from .obligations import state_guard_trigger
from .providers import CallBudgetExceeded, StageFailure
from .store import log


PROFILE = obj(summary=TEXT, anchor_ids=arr(TEXT, 1), actors=STRINGS,
              business_objects=STRINGS, boundaries=STRINGS)
SCOPE_DECISION = obj(
    projection_id=TEXT, scope={'enum': ['Required', 'Optional', 'Outside', 'Unknown', 'Covered']},
    reason=TEXT, anchor_ids=STRINGS)
SCOPE_DECISION['properties']['expectation_id'] = STRING
SCOPE = obj(profile=PROFILE, decisions=arr(SCOPE_DECISION, 1))
SCOPE_BATCH_SIZE = 6
SCOPE_ELEMENT_LIMIT = 160


def _exception_anchors(model, obligation):
    """Keep an approval outcome in scope when its branch has no implementation."""
    event = obligation['trigger'] + ' ' + obligation['condition']
    rejection = re.compile(r'拒绝|驳回|不批准|\breject(?:ed|ion)?\b|\bdeclin(?:ed|e)\b', re.I)
    if (model['model_type'] not in ('ActivityDiagram','SequenceDiagram')
            or obligation['kind'] not in ('action','postcondition','interaction','process_step','decision_branch')
            or not rejection.search(event)):
        return []
    edges = [e for e in model['elements'] if e['kind'] in ('control_flow','operand','combined_fragment')]
    direct = [e for e in edges if rejection.search(e['properties'].get('guard',''))]
    if direct or model['model_type'] != 'ActivityDiagram':
        return direct[:2]
    guarded_sources = {e['properties'].get('source') for e in edges
                       if re.fullmatch(r'approved|批准|已批准|通过', e['properties'].get('guard',''), re.I)}
    return [e for e in edges if e['properties'].get('source') in guarded_sources
            and e['properties'].get('guard','').casefold()=='else'][:1]


def _manual(model, projection, obligation, override):
    declared = model['requirement_ids']
    if declared and projection['requirement_id'] not in declared:
        return 'Outside', '此需求在此文件声明的范围之外'
    if override:
        if override['applicability'] == 'Applicable':
            return 'Required', '该需求对当前模型类型的适用性已经确认'
        if override['applicability'] == 'Not Applicable':
            return 'Outside', '该需求对当前模型类型的适用性已确认排除'
        return 'Unknown', '人工适用性结论仍待核实'
    if obligation['expectation']:
        return 'Required', '经确认的约束明确指定了该模型类型'
    return None


def assess_model_scope(state, model, projections, obligations, reviewed, runner):
    """Scope approval is independent of the presence of the required witness."""
    results, profile = {}, None
    tests = []
    for projection in projections:
        obligation = obligations[projection['obligation_id']]
        key = (projection['requirement_id'], model['model_type'])
        manual = _manual(model, projection, obligation, reviewed.get(key))
        if manual:
            status, reason = manual
            results[projection['id']] = dict(scope=status, reason=reason, evidence=[])
        else:
            tests.append(projection)

    index = {e['id']: e for e in model['elements']}
    elements = model['elements'][:SCOPE_ELEMENT_LIMIT]
    aliases = {e['id']: f'E{i:03d}' for i,e in enumerate(elements, 1)}
    source_ids = {v:k for k,v in aliases.items()}

    def compress(value):
        if isinstance(value, str):
            return aliases.get(value,value)
        if isinstance(value, list):
            return [compress(item) for item in value]
        if isinstance(value, dict):
            return {k:compress(v) for k,v in value.items()}
        return value

    scope_elements = [{**compress({k:e[k] for k in ('id','properties')}), 'kind':e['kind'], 'name':e['name']}
                      for e in elements]
    expectations = {}
    for obligation in obligations.values():
        exp = obligation['expectation']
        if exp and exp['model_type'] == model['model_type']:
            expectations.setdefault(obligation['requirement_id'], {})[exp['id']] = exp

    complete_inventory = len(scope_elements) == len(index) and model['complete']
    batches = deque(tests[i:i+SCOPE_BATCH_SIZE] for i in range(0, len(tests), SCOPE_BATCH_SIZE))
    if not runner or not scope_elements:
        for p in tests:
            results[p['id']] = dict(scope='Unknown', reason='当前缺少可验证的模型业务范围证据', evidence=[])
        return results, profile
    while batches:
        batch = batches.popleft()
        projection_ids = {f'P{i:02d}':p['id'] for i,p in enumerate(batch, 1)}
        projection_by_alias = dict(zip(projection_ids, batch))
        allowed = {}
        tasks = []
        for alias,p in zip(projection_ids, batch):
            o = obligations[p['obligation_id']]
            task = {'projection_id': alias, 'responsibility': p['responsibility'],
                    **{k: o[k] for k in ('kind', 'actor', 'trigger', 'condition', 'business_objects')}}
            guard_trigger = state_guard_trigger(o, obligations) if model['model_type'] == 'StateMachineDiagram' else ''
            if guard_trigger:
                task['trigger'] = guard_trigger
            if (o['kind'] == 'postcondition' or guard_trigger) and task['trigger']:
                # An outcome's absence must not influence whether its trigger
                # belongs to this diagram. Keep outcome wording for verification.
                task['scope_basis'] = 'trigger'
                allowed[alias] = {}
            else:
                allowed[alias] = expectations.get(p['requirement_id'], {})
                task.update(scope_basis='claim', text=o['text'], source=[ref['quote'] for ref in o['evidence']],
                            reviewed_expectations=[{k:v for k,v in exp.items() if k not in ('evidence','review_status')}
                                                   for exp in allowed[alias].values()])
            tasks.append(task)

        def verify(data):
            ids = [decision['projection_id'] for decision in data['decisions']]
            if len(ids) != len(allowed) or set(ids) != allowed.keys():
                raise ContractError('Scope requires one decision per supplied projection')

        def bind(ids):
            refs = [r for ident in dict.fromkeys(ids) for r in index[source_ids[ident]]['evidence']]
            verify_sources(refs, state['documents'], {model['id']})
            return refs

        try:
            data = runner.run('model_scope', {'model_type': model['model_type'],
                'model': {'elements': scope_elements, 'inventory_complete': complete_inventory,
                          'scope_complete': model['scope_complete'], 'requirement_ids': model['requirement_ids']},
                'tasks': tasks}, SCOPE, verify)
        except StageFailure as error:
            if len(batch) > 1 and (error.diagnostic.get('failure_kind') == 'truncated_output'
                                  or error.diagnostic.get('validation_error')):
                middle = len(batch) // 2
                batches.extendleft(reversed((batch[:middle], batch[middle:])))
                continue
            data = None
        except CallBudgetExceeded:
            data = None
        if data is None:
            log(state, 'model_scope_not_verified', model_id=model['id'], projections=len(batch))
            for p in batch:
                results[p['id']] = dict(scope='Unknown', reason='自动范围分析未完成', evidence=[], incomplete=True)
            continue
        profile_anchors = data['profile']['anchor_ids']
        if profile is None and set(profile_anchors) <= source_ids.keys():
            profile = {**data['profile'], 'evidence': bind(profile_anchors),
                       'anchor_ids': [source_ids[i] for i in profile_anchors]}
        for decision in data['decisions']:
            alias = decision['projection_id']
            status = decision['scope']
            anchors = decision['anchor_ids']
            reason = decision['reason']
            if not set(anchors) <= source_ids.keys() or status in ('Required','Optional','Outside') and not anchors:
                status, anchors, reason = 'Unknown', [], '范围判断缺少当前模型中的有效定位依据'
            elif status == 'Covered':
                if model['model_type'] == 'StateMachineDiagram':
                    # An existing rule can cover one edge without covering the
                    # event or guard on a predecessor. An ID alone proves no equivalence.
                    if any(index[source_ids[i]]['kind'] in ('state', 'transition') for i in anchors):
                        status, reason = 'Required', '已定位相关生命周期场景，需分别核查动作、条件和结果'
                    else:
                        status, reason = 'Unknown', '尚未定位可核查此义务的生命周期场景'
                elif decision.get('expectation_id') not in allowed[alias]:
                    status, reason = 'Unknown', '无法确认已有规则覆盖同一项义务'
            if (status=='Outside' and model['model_type']=='UseCaseDiagram' and anchors
                and all(index[source_ids[i]]['kind']=='actor' for i in anchors)):
                # Recheck a capability anchored to an actor even when no use
                # case or association has been modeled for that actor.
                status, reason = 'Required', '以图中定位的参与者核查该功能在系统边界上的覆盖'
            if status == 'Outside' and not complete_inventory:
                status, reason = 'Unknown', '模型解析或范围清单不完整，暂无法排除该场景'
            pid = projection_ids[alias]
            obligation = obligations[projection_by_alias[alias]['obligation_id']]
            exception_ids = [aliases[e['id']] for e in _exception_anchors(model,obligation) if e['id'] in aliases]
            if status in ('Outside','Unknown') and exception_ids:
                status, anchors = 'Required', exception_ids
                reason = '本图包含该义务的审批分支，需核实分支中的后续行为'
            if status == 'Required' and model['model_type'] == 'UseCaseDiagram' and obligation['kind'] == 'action':
                if re.fullmatch(r'(?:本)?系统|system',obligation['actor'].strip(),re.I):
                    status, reason = 'Optional', '系统内部动作可随外部用例表达'
            if status == 'Required' and model['model_type'] == 'ActivityDiagram' and obligation['kind'] == 'constraint':
                status, reason = 'Optional', '活动图可补充表达该通用约束，缺少细节时不直接报遗漏'
            results[pid] = {'projection_id':pid, 'scope':status, 'reason':reason,
                            'anchor_ids':[source_ids[i] for i in anchors], 'evidence':bind(anchors)}
            if status=='Covered':
                results[pid]['expectation_id'] = decision['expectation_id']
    return results, profile


def apply_business_scope(state, projections, obligations, reviewed, types, runner):
    for p in projections:
        p['model_scopes'] = []
    profiles = {p['model_id']: p for p in state.get('model_scopes', []) if p['model_type'] not in types}
    for model in state['models']:
        if model['model_type'] not in types:
            continue
        eligible = [p for p in projections if p['model_type'] == model['model_type']
                    and p['applicability'] != 'Not Applicable']
        if not runner:
            # Preserve the reviewed offline fixture and lexical mapping workflow.
            continue
        decisions, profile = assess_model_scope(state, model, eligible, obligations, reviewed, runner)
        if profile:
            profiles[model['id']] = {'model_id': model['id'], 'model_type': model['model_type'], **profile}
        for p in eligible:
            p['model_scopes'].append({'model_id': model['id'], **decisions[p['id']]})
    if runner:
        for p in projections:
            statuses = {row['scope'] for row in p['model_scopes']}
            if not statuses:
                continue
            p['applicability'] = ('Applicable' if statuses & {'Required','Optional'} else
                                  'Uncertain' if 'Unknown' in statuses else 'Not Applicable')
            p['decision_origin'] = 'uml_responsibility_and_model_scope'
    else:
        for p in projections:
            p.pop('model_scopes')
    state['model_scopes'] = list(profiles.values())
