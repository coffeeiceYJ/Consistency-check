"""Source-bound verification facets and explicit UML modeling responsibilities.

These are analysis artifacts, not new business requirements or human approvals.
Reviewed expectations retain their existing deterministic verification semantics.
"""
from copy import deepcopy
from collections import deque
import re

from .contracts import (ContractError, MODEL_TYPES, TEXT, STRING, STRINGS, obj, arr,
                        validate, verify_sources, confirmed_requirements, digest, sid)
from .providers import CallBudgetExceeded, StageFailure
from .mapping import key
from .store import log

ANALYSIS_VERSION = 7
EXTRACTION_REVISION = 4
KINDS = ('action','precondition','postcondition','condition','business_object','attribute',
         'multiplicity','ordering','atomicity','state_transition','constraint',
         'capability','interaction','process_step','decision_branch','class_presence')
EXTRACTION = obj(requirements=arr(obj(requirement_id=TEXT, facets=arr(obj(
    kind={'enum':list(KINDS)}, text=TEXT, condition=STRING, trigger=STRING,
    source_ids=arr(TEXT), covers=STRINGS))),1))
EXTRACTION_ENVELOPE = obj(requirements=arr({}))


GROUNDING_ERROR = 'Obligation wording must come from a source span or a matching reviewed field'


def field_parts(requirement):
    parts=[]
    if requirement['action']:
        parts.append({'id':'action','kind':'action','text':requirement['action']})
    for field,kind in (('preconditions','precondition'),('postconditions','postcondition'),
                       ('conditions','condition'),('constraints','constraint')):
        parts.extend({'id':f'{field}:{i}','kind':kind,'text':text} for i,text in enumerate(requirement[field]))
    return parts


def extraction_input(requirements):
    return {'requirements':[{'id':r['id'],'text':r['text'],'actor':r['actor'],
        'business_objects':r['business_objects'],'parts':field_parts(r),
        'source_catalog':[{'id':f'S{i+1:03d}',**ref} for i,ref in enumerate(r['source'])],
        'reviewed_expectations':[e for e in r['expectations'] if e['review_status']=='Confirmed']}
        for r in requirements]}


def verify_extraction(data,payload,documents, *, supplement=False):
    validate(EXTRACTION,data)
    parents={r['id']:r for r in payload['requirements']}
    ids=[r['requirement_id'] for r in data['requirements']]
    if len(ids)!=len(parents) or set(ids)!=set(parents):
        raise ContractError('Obligation extraction must cover each parent requirement exactly once')
    for row in data['requirements']:
        parent=parents[row['requirement_id']]
        catalog={a['id']:{k:v for k,v in a.items() if k!='id'} for a in parent['source_catalog']}
        required={p['id'] for p in parent['parts']};covered=set()
        for facet in row['facets']:
            source_ids=facet['source_ids']
            if len(set(source_ids))!=len(source_ids) or not set(source_ids)<=catalog.keys():
                raise ContractError('Obligation source IDs must belong to its parent requirement')
            refs=[catalog[i] for i in source_ids] if source_ids else list(catalog.values())
            verify_sources(refs,documents)
            if not set(facet['covers'])<=required:
                raise ContractError('Unknown structured requirement part')
            if supplement:
                compatible = {'postcondition': {'postcondition'}, 'condition': {'condition','precondition'},
                              'precondition': {'condition','precondition'}}
                if any(facet['kind'] not in compatible.get(p['kind'], {facet['kind']})
                       for p in parent['parts'] if p['id'] in facet['covers']):
                    raise ContractError('A structured condition or postcondition needs its own matching obligation kind')
            quotes = [a['quote'] for a in refs]
            def grounded(text, kinds, covered_only=False):
                return (not text or any(text in quote for quote in quotes)
                        or any(text == part['text'] and part['kind'] in kinds
                               and (not covered_only or part['id'] in facet['covers'])
                               for part in parent['parts']))
            behavioral_actions = {'capability', 'interaction', 'process_step', 'state_transition'}
            kinds = {facet['kind']} | ({'action'} if facet['kind'] in behavioral_actions else set())
            if not (grounded(facet['text'], kinds | (
                        {'precondition', 'condition'} if facet['kind'] in ('precondition', 'condition') else set()), True)
                    and grounded(facet['condition'], {'precondition', 'condition'})
                    and grounded(facet['trigger'], {'action', 'condition', 'precondition'})):
                raise ContractError(GROUNDING_ERROR)
            covered.update(facet['covers'])
        if supplement:
            continue
        if covered!=required:
            raise ContractError('Obligations omit structured action, condition, outcome or constraint fields')
        for part in parent['parts']:
            allowed={'postcondition':{'postcondition'},'precondition':{'precondition','condition'},
                     'condition':{'precondition','condition'}}.get(part['kind'])
            if allowed and not any(part['id'] in f['covers'] and f['kind'] in allowed for f in row['facets']):
                raise ContractError('A structured condition or postcondition needs its own matching obligation kind')
        if any(f['kind']=='postcondition' and not f['trigger'] for f in row['facets']) and any(f['kind']=='action' for f in row['facets']):
            raise ContractError('A postcondition must identify its explicit triggering action')
    return data


def _obligation(r,kind,text,condition='',trigger='',evidence=None,expectation=None,origin='source_decomposition'):
    return {'id':sid('OBL-',r['id'],kind,text,condition,trigger,expectation['id'] if expectation else None),
        'requirement_id':r['id'],'kind':kind,'text':text,'actor':r['actor'],
        'business_objects':deepcopy(r['business_objects']),'condition':condition,'trigger':trigger,
        'evidence':deepcopy(evidence or r['source']),'expectation':deepcopy(expectation),
        'dependency_ids':[],'origin':origin,'source_review_status':r['review_status']}


def expectation_kind(exp):
    return {'attribute':'attribute','multiplicity':'multiplicity','order':'ordering','atomic':'atomicity',
            'transition':'state_transition','guard':'condition','presence':'business_object' if exp['model_type']=='ClassDiagram' else 'action',
            'actor':'action'}.get(exp['rule'],'constraint')


def structured_obligations(requirement):
    condition = '；'.join(dict.fromkeys(requirement['preconditions'] + requirement['conditions']))
    trigger = causal_trigger(requirement) or requirement['action']
    return [_obligation(requirement, part['kind'], part['text'], condition,
                        trigger if part['kind']=='postcondition' else '',
                        origin='structured_field')
            for part in field_parts(requirement)]


def causal_trigger(requirement):
    # Bind explicit introductory temporal clauses to their exact source span.
    for ref in requirement['source']:
        for line in ref['quote'].splitlines():
            match = re.match(r'^\s*(?:\d+[.、]\s*)?([^。；，,]{2,65}?)后[，,]', line)
            if match:
                return match[1] + '后'
            match = re.match(r'^\s*(?:\d+[.)]\s*)?(after\s+[^,]{2,70}),', line, re.I)
            if match:
                return match[1]
    return ''


def build_obligations(state,runner=None):
    requirements=confirmed_requirements(state)
    signature=digest({'version':ANALYSIS_VERSION,'extraction_revision':EXTRACTION_REVISION,
                      'requirements':requirements,'live':runner is not None})
    if state.get('obligation_baseline')==signature and state.get('obligations'):
        return state['obligations']
    rows=[]
    if runner and requirements:
        batches=deque(requirements[i:i+3] for i in range(0,len(requirements),3))
        while batches:
            batch=batches.popleft();payload=extraction_input(batch)
            parents = {row['id']:row for row in payload['requirements']}
            accepted = {}
            def verify_supplements(data):
                accepted.clear()
                for row in data['requirements']:
                    if not isinstance(row,dict) or not isinstance(row.get('requirement_id'),str):
                        continue
                    ident = row['requirement_id']
                    if ident not in parents or sum(isinstance(r,dict) and r.get('requirement_id')==ident
                                                   for r in data['requirements']) != 1:
                        continue
                    try:
                        verify_extraction({'requirements':[row]}, {'requirements':[parents[ident]]},
                                          state['documents'], supplement=True)
                    except ContractError:
                        if len(batch)==1:
                            raise
                    else:
                        accepted[ident] = row['facets']
                if len(batch)==1 and not accepted:
                    raise ContractError('Obligation extraction must return the supplied requirement ID')
            try:
                runner.run('obligations',payload,EXTRACTION,verify_supplements,
                           response_schema=EXTRACTION_ENVELOPE,retry_validation=False)
            except CallBudgetExceeded:
                for r in batch:
                    rows.extend(structured_obligations(r))
                    log(state,'obligation_extraction_fallback',requirement_id=r['id'],reason='call_budget')
                continue
            except StageFailure as error:
                invalid_output = bool(error.diagnostic.get('validation_error'))
                truncated = error.diagnostic.get('failure_kind') == 'truncated_output'
                if len(batch)==1:
                    r = batch[0]
                    fallback = structured_obligations(r)
                    if not invalid_output:
                        raise
                    if not fallback:
                        fallback = [_obligation(r, 'constraint', r['original_text'])]
                    for obligation in fallback:
                        obligation['origin'] = 'reviewed_field_fallback'
                    rows.extend(fallback)
                    log(state, 'obligation_extraction_fallback', requirement_id=r['id'],
                        reason='obligation_output_validation_failed')
                    continue
                if not (truncated or invalid_output):
                    raise
                middle=len(batch)//2;batches.extendleft(reversed([batch[:middle],batch[middle:]]))
                log(state,'llm_batch_split',stage='obligations',requirements=len(batch));continue
            for r in batch:
                if r['id'] not in accepted:
                    batches.appendleft([r])
                    continue
                facets = accepted[r['id']]
                covered = {part for facet in facets for part in facet['covers']}
                rows.extend(item for part,item in zip(field_parts(r),structured_obligations(r)) if part['id'] not in covered)
                for f in facets:
                    refs=[r['source'][int(i[1:])-1] for i in f['source_ids']] or r['source']
                    trigger = (causal_trigger(r) or f['trigger']) if f['kind']=='postcondition' else f['trigger']
                    rows.append(_obligation(r,f['kind'],f['text'],f['condition'],trigger,refs))
    else:
        for r in requirements:
            rows.extend(structured_obligations(r))
    for r in requirements:
        for name in r['business_objects']:
            rows.append(_obligation(r,'business_object',name,origin='structured_field'))
        for exp in r['expectations']:
            if exp['review_status']=='Confirmed':
                rows.append(_obligation(r,expectation_kind(exp),r['text'],exp['context'],
                    expectation=exp,evidence=exp['evidence'],origin='reviewed_expectation'))
    rows=list({o['id']:o for o in rows}.values())
    by_requirement = {}
    for o in rows:
        by_requirement.setdefault(o['requirement_id'], []).append(o)
    for o in rows:
        siblings = by_requirement[o['requirement_id']]
        if o['trigger']:
            o['dependency_ids']=[a['id'] for a in siblings
                if a['kind'] in ('action', 'capability', 'interaction', 'process_step', 'state_transition')
                and (a['text'] in o['trigger'] or o['trigger'] in a['text']) and not a['expectation']]
        o['context_of'] = context_of(o, siblings)
    state['obligations']=rows;state['obligation_baseline']=signature
    state['obligation_applicabilities']=[];state['obligation_mappings']=[]
    state['obligation_results']=[];state['requirement_assessments']=[]
    log(state,'obligations_generated',count=len(rows),analysis_version=ANALYSIS_VERSION,
        mode='live' if runner else 'reviewed-structured-fields')
    return rows


def context_of(obligation, siblings):
    """Return the executable claims that use this facet as context."""
    if obligation['expectation']:
        return []
    kind = obligation['kind']
    text = key(obligation['text'])
    atomic = [o for o in siblings if o['kind']=='atomicity' and o['evidence']==obligation['evidence']]
    result = []
    for other in siblings:
        if other['id'] == obligation['id']:
            continue
        exp = other['expectation']
        if kind=='constraint' and other in atomic and len(atomic)==1 and any(term in text for term in ('原子','atomic')):
            result.append(other['id'])
        if kind == 'action' and obligation['trigger'] and other['kind']=='postcondition' and not exp:
            same_trigger = key(obligation['trigger']) == key(other['trigger'])
            same_condition = key(obligation['condition']) == key(other['condition'])
            if same_trigger and same_condition:
                object_names = [key(name) for name in obligation['business_objects']]
                other_text = key(other['text'])
                if text == other_text or any(name and name in text and name in other_text
                    and len(text.removeprefix(name).removesuffix(name))>=2
                    and text.removeprefix(name).removesuffix(name) == other_text.removeprefix(name).removesuffix(name)
                    for name in object_names):
                    result.append(other['id'])
        if kind not in ('precondition', 'condition') or other['kind'] not in (
            'postcondition', 'ordering', 'atomicity', 'action', 'decision_branch',
            'interaction', 'process_step', 'state_transition'
        ) or exp:
            continue
        terms = (key(other[field]) for field in ('condition', 'trigger', 'text'))
        if text and any(text in term for term in terms):
            result.append(other['id'])
    return result


# Each entry specifies the claim a diagram can establish, and admissible witnesses.
DUTIES={
    'action':{
        'UseCaseDiagram':('功能及参与者','usecase'),
        'SequenceDiagram':('消息交互及发送接收职责','message'),
        'ActivityDiagram':('可执行业务动作','action'),
        'StateMachineDiagram':('触发业务动作的状态转换','transition')},
    'business_object':{'ClassDiagram':('业务对象结构','class')},
    'attribute':{'ClassDiagram':('所属业务类上的显式属性','attribute')},
    'multiplicity':{'ClassDiagram':('目标关联端数量约束','association aggregation composition')},
    'capability':{'UseCaseDiagram':('系统边界上的功能及参与者','usecase')},
    'interaction':{'SequenceDiagram':('场景中的消息交互及参与方','message')},
    'process_step':{'ActivityDiagram':('业务流程中的可执行动作','action')},
    'decision_branch':{
        'ActivityDiagram':('业务决策的可达分支和守卫','control_flow'),
        'SequenceDiagram':('当前交互中的组合片段分支','combined_fragment operand'),
        'StateMachineDiagram':('生命周期决策对应的状态转换','transition')},
    'class_presence':{'ClassDiagram':('明确要求独立建模的类','class')},
    'postcondition':{
        'SequenceDiagram':('触发交互之后产生业务结果的消息路径','message'),
        'ActivityDiagram':('触发动作之后产生业务结果的控制或对象流','action'),
        'StateMachineDiagram':('从可达源状态到业务结果状态的转换','transition state')},
    'state_transition':{
        'StateMachineDiagram':('事件、源状态及目标状态','transition')},
    'ordering':{
        'SequenceDiagram':('分支兼容的消息执行先后','message'),
        'ActivityDiagram':('控制流中的必要执行先后','action'),
        'StateMachineDiagram':('转换路径中的必要执行先后','transition')},
    'atomicity':{'SequenceDiagram':('检查与写入所在的共同 critical 片段','message')},
    'constraint':{
        'ClassDiagram':('对象上的显式结构或静态约束','constraint attribute association'),
        'SequenceDiagram':('交互中的显式业务约束','message combined_fragment operand'),
        'ActivityDiagram':('流程中的显式业务约束','action decision control_flow'),
        'StateMachineDiagram':('生命周期中的显式业务约束','transition state')},
}
for _kind in ('condition','precondition'):
    DUTIES[_kind]={
        'SequenceDiagram':('消息或组合片段的显式触发条件','message combined_fragment operand'),
        'ActivityDiagram':('动作或分支的显式守卫条件','action decision control_flow'),
        'StateMachineDiagram':('转换的显式守卫或事件条件','transition')}


def state_guard_trigger(obligation, by_id):
    if obligation['kind'] not in ('condition', 'precondition') or obligation['expectation']:
        return ''
    outcomes = [by_id[ident] for ident in obligation.get('context_of', []) if ident in by_id]
    triggers = {o['trigger'] for o in outcomes if o['kind'] == 'postcondition'
                and o['trigger'] and o.get('dependency_ids')}
    return next(iter(triggers)) if len(triggers) == 1 else ''


def project_obligations(obligations,model_types):
    if not set(model_types)<=set(MODEL_TYPES):raise ContractError('Unsupported obligation model type')
    by_id = {o['id']: o for o in obligations}
    output=[]
    for o in obligations:
        for mt in MODEL_TYPES:
            if mt not in model_types:continue
            duty=DUTIES[o['kind']].get(mt)
            exp=o['expectation']
            if exp and exp['model_type']!=mt:duty=None
            if exp and exp['model_type']==mt and not duty:
                duty=('经确认的 UML 约束',exp['subject']['kind'] or exp['target']['kind'])
            context = not exp and (o['kind']=='business_object' or o.get('context_of'))
            if context and not (mt == 'StateMachineDiagram' and state_guard_trigger(o, by_id)):
                duty=None
            applicable='Applicable' if duty else 'Not Applicable'
            if duty and o['kind']=='constraint' and not exp:applicable='Uncertain'
            output.append({'id':sid('PROJ-',o['id'],mt),'obligation_id':o['id'],
                'requirement_id':o['requirement_id'],'model_type':mt,'applicability':applicable,
                'responsibility':duty[0] if duty else '随对应义务一起检查的上下文' if context else '此类图不承担该检查义务的表达职责',
                'element_kinds':duty[1].split() if duty else [],'evidence':deepcopy(o['evidence']),
                'decision_origin':'uml_responsibility_matrix','review_status':'Pending'})
    return output
