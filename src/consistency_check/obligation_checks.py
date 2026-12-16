"""Evidence-bound obligation verdicts, graph guards and conservative coverage summaries."""
from collections import defaultdict, deque
from copy import deepcopy

from .contracts import ContractError, TEXT, STRING, STRINGS, NUMBER, obj, arr, digest, validate, verify_sources
from .providers import CallBudgetExceeded, StageFailure
from .vendor.model_client import ModelError
from .structural_mapping import structural_context
from .structure_verdicts import class_constraint_verdict
from .mapping import Normalizer
from .obligations import state_guard_trigger

DECISION = obj(
    projection_id=TEXT,
    requirement_summary=TEXT,
    model_finding=TEXT,
    witness_element_ids=STRINGS,
    trigger_element_ids=STRINGS,
    difference={'enum': ['Same', 'Different', 'Unknown']},
    violates_requirement={'enum': ['Yes', 'No', 'Unknown']},
    reasoning=TEXT,
    result={'enum': ['Consistent', 'Missing', 'Conflict', 'Uncertain']},
    confidence=NUMBER,
)
DECISION['properties']['failure_part'] = {'enum': ['trigger', 'branch', 'outcome', 'ordering', 'atomicity', 'structure', '']}
DECISION['properties']['suggestion'] = STRING
DECISION['properties']['subject_element_ids'] = STRINGS
DECISION['properties']['target_element_ids'] = STRINGS
DECISION['properties']['possible_equivalent_element_ids'] = STRINGS
DECISION['properties']['evidence_assessment'] = {
    'enum': ['ExplicitContradiction', 'AbsentInInventory', 'Ambiguous', 'Demonstrated']}
DECISIONS = obj(decisions=arr(DECISION, 1))
DECISION_ENVELOPE = obj(decisions=arr({}))
ELEMENT_ID_FIELDS = ('witness_element_ids','trigger_element_ids','subject_element_ids',
                     'target_element_ids','possible_equivalent_element_ids')
MAX_INVENTORY=200
FULL_REVIEW_BUDGET_DIVISOR = 5


def verify_verdict_fields(decision):
    result = decision['result']
    difference = decision['difference']
    violation = decision['violates_requirement']
    if result == 'Consistent' and (decision.get('failure_part') or decision.get('suggestion', '').strip()):
        raise ContractError(
            'Consistent conflicts with failure_part or suggestion. Reassess the requirement and model evidence before choosing a verdict.'
        )
    if result == 'Consistent' and (difference == 'Unknown' or violation != 'No'):
        raise ContractError('Consistent requires a known difference status and violates_requirement=No.')
    if result in ('Missing', 'Conflict') and (difference, violation) != ('Different', 'Yes'):
        raise ContractError('Missing and Conflict require difference=Different and violates_requirement=Yes.')
    if result == 'Uncertain' and 'Unknown' not in (difference, violation):
        raise ContractError('Uncertain requires an unresolved difference or violation status.')


def _reachable(start,edges):
    graph=defaultdict(list)
    for a,b in edges:graph[a].append(b)
    seen=set();queue=deque(start)
    while queue:
        item=queue.popleft()
        if item in seen:continue
        seen.add(item);queue.extend(graph[item])
    return seen


def _must_reach(start,targets,edges):
    unresolved = defaultdict(int)
    predecessors = defaultdict(list)
    for source, target in edges:
        unresolved[source] += 1
        predecessors[target].append(source)
    guaranteed = set(targets)
    queue = deque(guaranteed)
    while queue:
        for source in predecessors[queue.popleft()]:
            unresolved[source] -= 1
            if unresolved[source] == 0 and source not in guaranteed:
                guaranteed.add(source)
                queue.append(source)
    return start in guaranteed


def _state_graph(model):
    transitions = [e for e in model['elements'] if e['kind'] == 'transition']
    edges = [(e['properties']['source'], e['properties']['target']) for e in transitions]
    starts = [e['id'] for e in model['elements'] if e['kind'] == 'initial']
    return starts, edges, _reachable(starts, edges)


def _missing_state_entry(obligation, models, task, decision, supplied):
    """Verify the missing entry identified by a full-inventory semantic decision."""
    if (obligation['kind'] != 'postcondition' or not obligation['trigger'] or len(models) != 1
            or not task['exhaustive_inventory'] or decision['result'] != 'Missing'
            or decision.get('failure_part') != 'trigger'
            or decision.get('evidence_assessment') != 'AbsentInInventory'
            or decision.get('possible_equivalent_element_ids') or decision['trigger_element_ids']
            or {row['scope'] for row in task['business_scope']} != {'Required'}):
        return None
    model = models[0]
    if not (model['complete'] and model['scope_complete']):
        return None
    entry_ids = decision.get('subject_element_ids', [])
    if len(entry_ids) != 1:
        return None
    entry = supplied[entry_ids[0]]
    if entry['kind'] != 'state':
        return None
    outcomes = [supplied[ident] for ident in decision['witness_element_ids']
                if supplied[ident]['kind'] == 'transition']
    if not outcomes or any(e['properties']['source'] != entry['id'] for e in outcomes):
        return None
    starts, edges, live = _state_graph(model)
    if len(starts) != 1 or len(live) < 2 or entry['id'] in live or any(
            target == entry['id'] and source != entry['id'] for source, target in edges):
        return None
    return entry, outcomes


def _unreachable_state_reason(model, entry, live, edges):
    if not live:
        return '无法从模型中确定状态机的初始路径'
    # Trace all upstream states. An isolated predecessor can explain why
    # the witness is blocked, even when its own source has incoming edges.
    upstream = _reachable([entry], [(target, source) for source, target in edges])
    incoming = {target for source, target in edges if source != target}
    roots = [e for e in model['elements'] if e['kind'] == 'state'
             and e['id'] in upstream and e['id'] not in incoming]
    if len(roots) == 1 and model.get('complete'):
        return f'状态“{roots[0]["name"]}”没有来自其他状态的入口，见证转换所在路径无法从初始状态到达'
    return '见证状态或转换无法从模型初始状态到达'


def positive_structure_check(obligation,projection,models,witness_ids,trigger_ids,normalizer=None):
    index={e['id']:e for m in models for e in m['elements']}
    owner={e['id']:m['id'] for m in models for e in m['elements']}
    if not witness_ids or any(i not in index for i in witness_ids+trigger_ids):
        return False,'缺少当前义务的有效模型见证'
    if any(index[i]['kind'] not in projection['element_kinds'] for i in witness_ids):
        return False,'见证元素类型不承担此检查义务的表达职责'
    mt=projection['model_type'];kind=obligation['kind']
    normalizer=normalizer or Normalizer()
    if mt=='ActivityDiagram':
        for m in models:
            edges=[(e['properties']['source'],e['properties']['target']) for e in m['elements'] if e['kind']=='control_flow']
            live=_reachable([e['id'] for e in m['elements'] if e['kind']=='initial'],edges)
            if any(owner[i]==m['id'] and index[i]['kind'] in ('action', 'control_flow', 'object_flow')
                   and index[i]['properties'].get('source', i) not in live for i in witness_ids+trigger_ids):
                return False,'动作见证无法从活动初始节点到达'
    if kind in ('precondition','condition'):
        guards=[index[i]['properties'].get('guard','') for i in witness_ids]
        guards.extend(c.get('guard','') for i in witness_ids for c in index[i]['properties'].get('contexts',[]))
        if not any(guards):return False,'未提供能表达前置或触发条件的显式守卫'
    if kind=='attribute':
        if mt!='ClassDiagram' or any(index[i]['kind']!='attribute' or index[i]['properties'].get('owner') not in index for i in witness_ids):
            return False,'状态或普通类节点不能证明所属类定义了属性'
        exp=obligation.get('expectation')
        if exp and any(not normalizer.equal(index[index[i]['properties']['owner']]['name'],exp['subject']['name'],'class') for i in witness_ids):
            return False,'属性见证所属业务类与明确的属性约束不一致'
    if mt=='StateMachineDiagram':
        for m in models:
            _, edges, live = _state_graph(m)
            for ident in witness_ids+trigger_ids:
                if owner[ident]!=m['id']:continue
                e=index[ident];entry=e['properties'].get('source') if e['kind']=='transition' else ident
                if entry not in live:
                    return False, _unreachable_state_reason(m, entry, live, edges)
        if kind=='action' and any(not (index[i]['properties'].get('event') or index[i]['properties'].get('effect')) for i in witness_ids):
            return False,'业务动作需要具有事件或效果的可达转换'
    if kind == 'decision_branch' and any(not index[i]['properties'].get('guard') for i in witness_ids):
        return False, '决策分支需要可定位的守卫证据'
    if kind in ('postcondition','ordering'):
        if not trigger_ids:return False,'后置结果或执行次序缺少触发动作见证'
        if len({owner[i] for i in witness_ids+trigger_ids})!=1:
            return False,'不能将不同模型文件中的元素拼成同一条执行路径'
        model=next(m for m in models if m['id']==owner[witness_ids[0]])
        if mt=='SequenceDiagram':
            for a in trigger_ids:
                for b in witness_ids:
                    first,second=index[a],index[b]
                    if second['kind'] != 'message':
                        return False, '后置交互需要消息见证'
                    if kind == 'postcondition' and first['kind'] in ('operand', 'combined_fragment'):
                        props = first['properties']
                        fragment = props.get('fragment', a); branch = props.get('branch')
                        contexts = second['properties'].get('contexts', [])
                        position = next((i for i,c in enumerate(contexts) if (c['id'], c['branch']) == (fragment, branch)), None)
                        if not props.get('guard') or position is None or any(
                            c['subtype'] in ('alt', 'opt', 'loop') for c in contexts[position+1:]
                        ):
                            return False, '结果消息没有在触发分支中无条件执行'
                        continue
                    if first['kind']!='message' or first['properties']['order']>=second['properties']['order']:
                        return False,'结果消息未位于触发消息之后'
                    ac={c['id']:c for c in first['properties'].get('contexts',[])}
                    for c in second['properties'].get('contexts',[]):
                        if c['id'] in ac and c['branch']!=ac[c['id']]['branch']:
                            return False,'触发消息和结果消息处于互斥分支'
                        if c.get('subtype') in ('alt','opt','loop') and c['id'] not in ac:
                            return False,'结果消息位于未由触发消息保证执行的条件片段'
        elif mt=='ActivityDiagram':
            if set(witness_ids)&set(trigger_ids):return False,'触发动作本身不能证明独立的后置结果'
            edges=[(e['properties']['source'],e['properties']['target']) for e in model['elements'] if e['kind'] in ('control_flow','object_flow')]
            starts = []
            for ident in trigger_ids:
                e = index[ident]
                if kind == 'postcondition' and e['kind'] == 'control_flow' and e['properties'].get('guard'):
                    starts.append(e['properties']['target'])
                elif e['kind'] == 'action':
                    starts.append(ident)
            if len(starts) != len(trigger_ids) or not all(_must_reach(a,set(witness_ids),edges) for a in starts):
                return False,'存在绕过后置结果的分支、终止路径或未验证环路'
        elif mt=='StateMachineDiagram':
            same_transition = set(witness_ids) & set(trigger_ids)
            if same_transition and (kind != 'postcondition' or any(
                    index[i]['kind'] != 'transition' or not index[i]['properties'].get('event')
                    or not index[i]['properties'].get('effect') for i in same_transition)):
                return False,'同一转换必须包含独立的触发事件和结果效果'
            # Keep transition IDs in the path so a different edge into the same
            # state cannot satisfy a required event or effect.
            transitions = [e for e in model['elements'] if e['kind']=='transition']
            edges = [(e['properties']['source'],e['id']) for e in transitions]
            edges += [(e['id'],e['properties']['target']) for e in transitions]
            targets=set(witness_ids)
            starts=[i if i in same_transition else index[i]['properties'].get('target', i)
                    for i in trigger_ids if index[i]['kind']=='transition'
                    or kind=='postcondition' and index[i]['kind']=='state']
            if len(starts)!=len(trigger_ids) or not all(_must_reach(a,targets,edges) for a in starts):
                return False,'触发转换之后无法保证到达所要求的业务结果状态'
    if kind=='atomicity':
        if len(witness_ids)<2:return False,'原子操作需要同时定位检查与写入交互'
        common=None
        orders = [index[i]['properties']['order'] for i in witness_ids]
        if len({owner[i] for i in witness_ids}) != 1 or orders != sorted(set(orders)):
            return False, '可用性检查与写入的消息必须来自同一模型并按执行顺序提供'
        contexts = {}
        for ident in witness_ids:
            current = index[ident]['properties'].get('contexts', [])
            ids={c['id'] for c in current if c.get('subtype')=='critical'}
            common=ids if common is None else common&ids
            for c in current:
                if c['id'] in contexts and contexts[c['id']] != c['branch']:
                    return False, '原子操作的消息位于互斥分支'
                contexts[c['id']] = c['branch']
        if not common:return False,'检查与写入没有共同的 critical 片段'
    return True,''


def _task(state,projection,obligation,models,exhaustive=False):
    selected={l['candidate_element_id'] for l in state.get('obligation_mappings',[])
              if l['projection_id']==projection['id'] and l['is_related'] and l['review_status'] not in ('Rejected','Deferred')}
    # Trigger obligations have their own retrieved mappings. They remain context.
    trigger_selected={l['candidate_element_id'] for l in state.get('obligation_mappings',[])
        if l['obligation_id'] in obligation['dependency_ids'] and l['model_type']==projection['model_type']
        and l['is_related'] and l['review_status'] not in ('Rejected','Deferred')}
    model_ids = {m['id'] for m in models}
    scopes = [s for s in projection.get('model_scopes', []) if s['model_id'] in model_ids]
    scope_anchors = {ident for s in scopes for ident in s.get('anchor_ids', [])}
    elements=[];truncated=False
    for m in models:
        ids={e['id'] for e in m['elements']} & (selected|trigger_selected|scope_anchors)
        if exhaustive:elements.extend(deepcopy(m['elements']))
        elif ids:
            context=structural_context(m,ids,48);elements.extend(context['elements']);truncated|=context['truncated']
    claim = {k: deepcopy(obligation[k]) for k in
             ('id','kind','text','actor','condition','trigger','business_objects','expectation')}
    if projection['model_type'] == 'StateMachineDiagram' and obligation['kind'] in ('condition', 'precondition'):
        siblings = {o['id']: o for o in state['obligations']}
        claim['trigger'] = state_guard_trigger(obligation, siblings) or claim['trigger']
    task = {'projection_id':projection['id'],'obligation':claim,
        'requirement_source':[ref['quote'] for ref in obligation['evidence']],
        'responsibility':projection['responsibility'],'eligible_witness_kinds':projection['element_kinds'],
        'business_scope':[{k:s[k] for k in ('model_id','scope','reason')} for s in scopes],
        'models':[{'id':m['id'],'complete':m['complete'],'scope_complete':m['scope_complete'],
                   'element_ids':[e['id'] for e in m['elements']]} for m in models],
        'elements':[{k:deepcopy(v) for k,v in e.items() if k!='evidence'} for e in elements],
        'selected_element_ids':sorted(selected),'trigger_context_ids':sorted(trigger_selected),
        'context_truncated':truncated,'exhaustive_inventory':exhaustive}
    if (exhaustive and projection['model_type'] == 'StateMachineDiagram'
            and obligation['kind'] == 'postcondition' and obligation['trigger']):
        entries = []
        for model in models:
            starts, edges, live = _state_graph(model)
            if len(starts) != 1 or len(live) < 2:
                continue
            incoming = {target for source, target in edges if source != target}
            outgoing = defaultdict(list)
            for element in model['elements']:
                if element['kind'] == 'transition':
                    outgoing[element['properties']['source']].append(element['id'])
            entries.extend({'state_id': e['id'], 'outgoing_transition_ids': outgoing[e['id']]}
                           for e in model['elements'] if e['kind'] == 'state'
                           and e['id'] not in live and e['id'] not in incoming and e['id'] in outgoing)
        if entries:
            task['unreachable_state_entries'] = entries
    return task


def _numbered_task(task):
    numbers = {e['id']:f'E{i:03d}' for i,e in enumerate(task['elements'],1)}
    def replace(value):
        if isinstance(value,str):
            return numbers.get(value,value)
        if isinstance(value,list):
            return [replace(item) for item in value]
        if isinstance(value,dict):
            return {k:replace(v) for k,v in value.items()}
        return value
    payload = {**task, 'elements': [replace(e) for e in task['elements']],
               'selected_element_ids': replace(task['selected_element_ids']),
               'trigger_context_ids': replace(task['trigger_context_ids']),
               'models': [{**m,'element_ids':[numbers[i] for i in m['element_ids'] if i in numbers]}
                          for m in task['models']]}
    if 'unreachable_state_entries' in task:
        payload['unreachable_state_entries'] = replace(task['unreachable_state_entries'])
    return payload, {number: ident for ident,number in numbers.items()}


def _mapped_class_structure(state, projection, obligation, models, task):
    if projection['model_type']!='ClassDiagram' or obligation['kind'] not in ('attribute','multiplicity'):
        return None
    candidates = {(link['candidate_element_id'],tuple(link['subject_element_ids']),tuple(link['target_element_ids'])):
                  link['confidence'] for link in state['obligation_mappings']
                  if link['projection_id']==projection['id'] and link['is_related'] and link.get('confidence',0)>=.7
                  and link['review_status'] not in ('Rejected','Deferred') and link.get('subject_element_ids')
                  and link.get('target_element_ids') and link['candidate_element_id'] in task['selected_element_ids']}
    if len(candidates)!=1:
        return None
    (witness,subject,target), confidence = next(iter(candidates.items()))
    supplied = {e['id']:e for e in task['elements']}
    if not set((witness,*subject,*target)) <= supplied.keys():
        return None
    decision = dict(witness_element_ids=[witness],subject_element_ids=subject,
                    target_element_ids=target,confidence=confidence)
    result = class_constraint_verdict(obligation,models,supplied,decision,Normalizer(state['synonyms']))
    if result and result[0] in ('Consistent','Conflict'):
        return (*result,confidence)
    return None


def _record(projection,result,reason,evidence=None,issue_id=None):
    return {'projection_id':projection['id'],'obligation_id':projection['obligation_id'],
        'requirement_id':projection['requirement_id'],'model_type':projection['model_type'],
        'responsibility':projection['responsibility'],'result':result,'reasoning':reason,
        'evidence':deepcopy(evidence or projection.get('evidence',[])),'issue_id':issue_id}


def check_obligations(state,runner,model_types):
    from .checks import issue
    types=set(model_types);obs={o['id']:o for o in state['obligations']}
    requirements={r['id']:r for r in state['requirements'] if r['review_status']=='Confirmed'}
    projections=[p for p in state.get('obligation_applicabilities',[]) if p['model_type'] in types]
    old_results=[r for r in state.get('obligation_results',[]) if r['model_type'] not in types]
    results={};issues=[];errors=[];pending=[];fallback=[];first_pass={}
    def emit(p,result,reason,evidence=None,confidence=0.,witness_ids=(),metadata=None,
             inventory=False,review_deferred=False,channel=None):
        o=obs[p['obligation_id']];exp=o['expectation'];r=requirements[o['requirement_id']]
        scopes = p.get('model_scopes', [])
        model_ids = sorted(s['model_id'] for s in scopes if s['scope']=='Required')
        if not model_ids:
            model_ids = sorted(s['model_id'] for s in scopes if s['scope']=='Optional')
        row=issue(r,p['model_type'],'Obligation · '+p['responsibility'],result,reason,
            confidence=confidence,expectation_id=exp['id'] if exp else o['id'],evidence=evidence or o['evidence'],
            model_id=model_ids[0] if len(model_ids)==1 else None,
            method='llm-obligation' if runner else 'offline-obligation')
        row.update(obligation_id=o['id'],projection_id=p['id'],obligation_kind=o['kind'],obligation_text=o['text'],
            responsibility=p['responsibility'],model_element_ids=list(witness_ids),model_element_id=next(iter(witness_ids),None),
            inventory_exhaustive=inventory)
        row.update(metadata or {})
        if channel:
            row['report_channel'] = channel
        elif result == 'Uncertain':
            row['report_channel'] = 'review'
        if 'model_scopes' in p:
            row['scope_model_ids'] = model_ids
        if review_deferred:
            row['review_deferred'] = 'exhaustive_call_budget'
        if inventory:
            row['verified_inventories']=[{'model_id':m['id'],'elements':len(m['elements']),
                'fingerprint':digest(m['elements']),'parse_complete':m['complete'],'scope_complete':m['scope_complete']}
                for m in state['models'] if m['model_type']==p['model_type'] and
                ('model_scopes' not in p or m['id'] in row['scope_model_ids']) and
                (not m['requirement_ids'] or p['requirement_id'] in m['requirement_ids'])]
        issues.append(row);results[p['id']]=_record(p,result,reason,row['evidence'],row['issue_id'])
    for p in projections:
        o=obs[p['obligation_id']]
        if p['applicability']!='Applicable':
            result=p['applicability']
            scope = p.get('model_scopes', [])
            reason = '。'.join(dict.fromkeys(row['reason'] for row in scope)) or p['responsibility']
            refs = o['evidence'] + [r for row in scope for r in row['evidence']]
            results[p['id']]=_record(p,result,reason,refs)
            if any(row.get('incomplete') for row in scope):
                errors.append({'stage':'model_scope','projection_id':p['id']})
            if result=='Uncertain':
                emit(p,result,reason,refs,channel='coverage')
            continue
        exp=o['expectation']
        matched=[i for i in state['issues'] if exp and i['model_type']==p['model_type'] and i['expectation_id']==exp['id']]
        definite=next((i for i in matched if i['result']!='Uncertain'),None)
        if definite:
            definite.update(obligation_id=o['id'],projection_id=p['id'],obligation_kind=o['kind'],obligation_text=o['text'],responsibility=p['responsibility'])
            results[p['id']]=_record(p,definite['result'],definite['reasoning'],definite['evidence'],definite['issue_id']);continue
        scopes = {row['model_id']: row['scope'] for row in p.get('model_scopes', [])}
        scope_to_check = 'Required' if 'Required' in scopes.values() else 'Optional'
        models=[m for m in state['models'] if m['model_type']==p['model_type'] and
                (not m['requirement_ids'] or p['requirement_id'] in m['requirement_ids'])
                and ('model_scopes' not in p or scopes.get(m['id']) == scope_to_check)]
        if not models:
            emit(p,'Uncertain','没有声明覆盖此需求的当前类型模型',channel='coverage');continue
        if not runner:
            emit(p,'Uncertain','离线模式未执行语义验证',channel='coverage');continue
        task = _task(state,p,o,models)
        mapped = _mapped_class_structure(state,p,o,models,task)
        if mapped:
            result, reason, ids, confidence = mapped
            index = {e['id']:e for m in models for e in m['elements']}
            refs = o['evidence']+[ref for ident in ids for ref in index[ident]['evidence']]
            verify_sources(refs,state['documents'])
            metadata = {'method':'llm-bound-structure'}
            if result=='Conflict':
                expected = o['expectation']['value']
                target = index[ids[-1]]['name']
                metadata.update(failure_part='structure',suggestion=f'将 {target} 端的多重性改为 {expected}。')
            emit(p,result,reason,refs,confidence,ids,metadata)
            continue
        if (p['model_type']=='ClassDiagram' and o['kind']=='attribute' and
                not any(e['kind']=='attribute' for e in task['elements'])
                and all(m['complete'] and m['scope_complete'] for m in models)
                and 'Unknown' not in scopes.values()
                and sum(len(m['elements']) for m in models)<=MAX_INVENTORY):
            task = _task(state,p,o,models,True)
        pending.append((p,o,models,task))
    def run_batches(items,exhaustive=False,call_ceiling=None):
        by_type=defaultdict(list)
        for item in items:by_type[item[0]['model_type']].append(item)
        batches=deque(batch[i:i+6] for batch in by_type.values() for i in range(0,len(batch),6))
        while batches:
            batch=batches.popleft();tasks={x[0]['id']:x for x in batch};resolved={}
            numbered = {item[0]['id']: _numbered_task(item[3]) for item in batch}

            def verify_one(d):
                verify_verdict_fields(d)
                p,o,models,t=tasks[d['projection_id']]
                supplied_ids={e['id'] for e in t['elements']}
                supplied={e['id']:e for m in models for e in m['elements'] if e['id'] in supplied_ids}
                witnesses=d['witness_element_ids'];triggers=d['trigger_element_ids']
                alternatives = d.get('possible_equivalent_element_ids', [])
                bindings = d.get('subject_element_ids', []) + d.get('target_element_ids', [])
                bindings = bindings + alternatives
                if any(i not in supplied for i in witnesses+triggers+bindings) or len(set(witnesses))!=len(witnesses) or len(set(triggers))!=len(triggers):
                    raise ContractError('Check witnesses must be distinct supplied elements')
                normalizer = Normalizer(state['synonyms'])
                result=d['result'];reason=d['reasoning'];confidence=d['confidence']
                part = d.get('failure_part')
                suggestion = d.get('suggestion')
                assessment = d.get('evidence_assessment')
                optional = bool(t['business_scope']) and all(row['scope']=='Optional' for row in t['business_scope'])
                structure = None
                if p['model_type']=='ClassDiagram' and result in ('Consistent','Conflict'):
                    structure = class_constraint_verdict(o,models,supplied,d,normalizer)
                if structure:
                    result,reason,witnesses = structure
                    triggers = []
                    part = 'structure' if result=='Conflict' else None
                    suggestion = None
                    if result=='Conflict':
                        target = next(e for m in models for e in m['elements'] if e['id']==witnesses[-1])
                        suggestion = f'将 {target["name"]} 端的多重性改为 {o["expectation"]["value"]}。'
                elif assessment=='Ambiguous' or alternatives and result in ('Missing','Conflict'):
                    result='Uncertain';reason='仍有可能的等价表达或业务语义未确认。'+reason
                    witnesses = list(dict.fromkeys(witnesses+alternatives))
                elif result=='Consistent':
                    ok,limit=positive_structure_check(o,p,models,witnesses,triggers,normalizer)
                    if (ok and p['model_type'] == 'StateMachineDiagram'
                            and o['kind'] in ('condition', 'precondition') and t['obligation']['trigger']):
                        if set(witnesses) != set(triggers) or any(
                                not supplied[ident]['properties'].get('guard') for ident in witnesses):
                            ok, limit = False, '未能把守卫与触发该业务动作的同一条转换对应起来'
                    if not ok:
                        result = 'Uncertain'
                        reason = limit + '。'
                        confidence = min(confidence, .3)
                if not structure and result=='Conflict' and (assessment!='ExplicitContradiction' or not witnesses):
                    result='Uncertain';reason='缺少明确的模型反证。'+reason
                if not structure and result=='Conflict' and o['kind'] in ('condition','precondition','decision_branch'):
                    explicit_guard = any(supplied[ident]['properties'].get('guard') or any(
                        c.get('guard') for c in supplied[ident]['properties'].get('contexts', []))
                        for ident in witnesses)
                    if not explicit_guard:
                        result='Uncertain';reason='未定位与该条件冲突的守卫或分支。'+reason
                if not structure and result=='Missing':
                    if optional:
                        result='Not Applicable';reason='当前文件可选表达此细节，未确认存在相关表达。'
                    elif not t['exhaustive_inventory'] or assessment!='AbsentInInventory':
                        result='Uncertain';reason='需要完整范围内的缺失证据，并排除可能的等价表达。'+reason
                if part=='atomicity' and o['kind']!='atomicity':
                    result='Uncertain';reason='原子性由独立规则核查，当前结论缺少该义务的证据。'
                    part = None
                    witnesses, triggers = [], []
                if confidence<.7:result='Uncertain'
                entry_root = None
                if (p['model_type'] == 'StateMachineDiagram' and o['kind'] == 'postcondition'
                        and result == 'Missing' and part == 'trigger' and d.get('subject_element_ids')):
                    entry_root = _missing_state_entry(o, models, t, d, supplied)
                    other_scope = any(row['scope'] in ('Optional', 'Unknown') for row in p.get('model_scopes', []))
                    if entry_root and not other_scope:
                        entry, outcomes = entry_root
                        witnesses = [entry['id'], *(e['id'] for e in outcomes)]
                        reason = (f'缺少“{o["trigger"]}”的入口转换。状态“{entry["name"]}”没有可进入的路径，'
                                  f'已有的后续转换因此无法实现“{o["text"]}”。')
                        condition = f'，并表达条件“{o["condition"]}”' if o['condition'] else ''
                        suggestion = (f'从业务允许的源状态补充进入“{entry["name"]}”的'
                                      f'“{o["trigger"]}”转换{condition}。')
                    else:
                        entry_root = None
                        result = 'Uncertain'
                        reason = '尚不能从完整状态图确认后续路径因缺少该入口转换而断开。'
                index={e['id']:e for m in models for e in m['elements']}
                refs = o['evidence'] + [ref for ident in witnesses+triggers for ref in index[ident]['evidence']]
                verify_sources(refs, state['documents'])
                if result in ('Missing', 'Conflict'):
                    refs += [r for row in p.get('model_scopes', []) if row['model_id'] in {m['id'] for m in models}
                             for r in row['evidence']]
                metadata = {'method':'llm-bound-structure'} if structure else {}
                if entry_root:
                    metadata.update(
                        method='llm-bound-structure',
                        repair_target=['state-entry', o['requirement_id'], entry['id']],
                    )
                if part and result in ('Missing','Conflict'):
                    metadata['failure_part'] = part
                    if suggestion:
                        metadata['suggestion'] = suggestion
                if exhaustive and result=='Missing' and part=='outcome' and p['model_type']=='ActivityDiagram':
                    located = set(triggers)
                    bypass = next((e for ident,e in supplied.items() if ident in located
                        and e['kind']=='control_flow' and e['properties'].get('guard')=='else'
                        and any(ref['quote'].strip().casefold()=='endif' for ref in e['evidence'])), None)
                    if bypass and o['trigger']:
                        reason = '决策没有显式处理“'+o['trigger']+'”的分支，默认路径跳过了“'+o['text']+'”。'
                        metadata = {'failure_part':'branch',
                                    'suggestion':'为该决策补充对应分支，并沿该分支执行业务结果。'}
                resolved[p['id']]=(result,reason,refs,confidence,list(dict.fromkeys(witnesses+triggers)),metadata)

            def verify(data):
                resolved.clear()
                supplied_rows = defaultdict(list)
                for row in data['decisions']:
                    if isinstance(row,dict) and isinstance(row.get('projection_id'),str):
                        supplied_rows[row['projection_id']].append(row)
                for ident in tasks:
                    try:
                        if len(supplied_rows[ident]) != 1:
                            raise ContractError('Check must return the supplied projection exactly once')
                        decision = deepcopy(supplied_rows[ident][0])
                        validate(DECISION,decision)
                        by_number = numbered[ident][1]
                        for field in ELEMENT_ID_FIELDS:
                            if field in decision:
                                decision[field] = [by_number.get(i,i) for i in decision[field]]
                        verify_one(decision)
                    except ContractError:
                        if len(batch)==1:
                            raise
            def record_failure(reason):
                for p,o,_,_ in batch:
                    errors.append({'stage':'obligation_absence' if exhaustive else 'obligation_check',
                                   'obligation_id':o['id'],'projection_id':p['id']})
                    if exhaustive:
                        result, original, refs, confidence, witnesses, metadata = first_pass[p['id']]
                        emit(p,result,original+' '+reason,refs,confidence,witnesses,metadata,channel='coverage')
                    else:
                        emit(p,'Uncertain',reason,channel='coverage')
            try:
                runner.run('obligation_absence' if exhaustive else 'obligation_check',
                    {'model_type':batch[0][0]['model_type'],'tasks':[numbered[x[0]['id']][0] for x in batch]},DECISIONS,verify,
                    call_ceiling=call_ceiling,response_schema=DECISION_ENVELOPE)
            except CallBudgetExceeded:
                if exhaustive:
                    for p,_,_,_ in batch:
                        result,reason,refs,confidence,witnesses,metadata=first_pass[p['id']]
                        emit(p,result,reason+' 本轮完整范围复核已达到调用预算。',refs,confidence,witnesses,
                             metadata,review_deferred=True,channel='coverage')
                else:
                    record_failure('本轮检查已达到调用预算，此项尚未完成语义核查。')
                continue
            except StageFailure as error:
                if error.diagnostic.get('failure_kind')=='truncated_output' and len(batch)>1:
                    middle=len(batch)//2;batches.extendleft(reversed([batch[:middle],batch[middle:]]));continue
                record_failure('完整范围复核失败，保留首次核查结果。' if exhaustive else '细粒度义务语义核查失败。')
                continue
            except (ContractError,ModelError):
                record_failure('完整范围复核失败，保留首次核查结果。' if exhaustive else '细粒度义务语义核查失败。')
                continue
            for item in batch:
                p,o,models,t = item
                if p['id'] not in resolved:
                    batches.appendleft([item])
                    continue
                result,reason,refs,confidence,witnesses,metadata=resolved[p['id']]
                complete=all(m['complete'] and m['scope_complete'] for m in models) and not any(
                    row['scope']=='Unknown' for row in p.get('model_scopes', []))
                can_review=complete and sum(len(m['elements']) for m in models)<=MAX_INVENTORY
                if result=='Uncertain' and not t['exhaustive_inventory'] and can_review:
                    first_pass[p['id']]=resolved[p['id']]
                    fallback.append((p,o,models,_task(state,p,o,models,True)))
                else:
                    review_needed=can_review and (witnesses or metadata.get('failure_part'))
                    emit(p,result,reason,refs,confidence,witnesses,metadata,t['exhaustive_inventory'],
                         channel='coverage' if result=='Not Applicable' or result=='Uncertain' and not review_needed else None)
    run_batches(pending)
    if fallback:
        fallback.sort(key=lambda item: (item[1]['expectation'] is None, not bool(first_pass[item[0]['id']][-1])))
        allowance = max(1,runner.max_calls//FULL_REVIEW_BUDGET_DIVISOR)
        run_batches(fallback,True,call_ceiling=runner.calls+allowance)
    state['obligation_results']=old_results+list(results.values())
    return issues,errors


def aggregate_obligations(state,model_types):
    types=set(model_types);by_projection={r['projection_id']:r for r in state.get('obligation_results',[])}
    grouped=defaultdict(list)
    for p in state.get('obligation_applicabilities',[]):
        if p['model_type'] in types:grouped[p['requirement_id'],p['model_type']].append(p)
    output=[]
    for (rid,mt),ps in grouped.items():
        relevant=[p for p in ps if p['applicability']!='Not Applicable']
        results = []
        optional_conflict = False
        for p in relevant:
            status = by_projection.get(p['id'], {'result':'Uncertain'})['result']
            scopes = {row['scope'] for row in p.get('model_scopes', [])}
            if 'Optional' in scopes and not scopes & {'Required','Unknown'}:
                optional_conflict |= status == 'Conflict'
            elif status != 'Not Applicable':
                results.append(status)
        if 'Conflict' in results or optional_conflict:result='Conflict'
        elif not results:result='Not Applicable'
        elif 'Missing' in results:result='Missing'
        elif results and all(x=='Consistent' for x in results):result='Consistent'
        else:result='Uncertain'
        output.append({'requirement_id':rid,'model_type':mt,'result':result,'total':len(results),
            'satisfied':results.count('Consistent'),'unresolved':results.count('Uncertain'),
            'projection_ids':[p['id'] for p in relevant],
            'note':'逐项义务均满足后才汇总为一致；未适用的图职责不参与覆盖计数'})
    state['requirement_assessments']=[r for r in state.get('requirement_assessments',[]) if r['model_type'] not in types]+output
    return output
