"""Group repairable findings while preserving all underlying check records."""
from collections import Counter
import re

from .contracts import digest, sid
from .mapping import key


DEFECTS = {'Missing', 'Conflict', 'Unsupported'}


def report_channel(issue):
    if issue['result'] in DEFECTS:
        return 'defect'
    if issue['result'] == 'Consistent':
        return 'verified'
    if issue['check_rule'] in ('Reverse Traceability', 'Parser Completeness'):
        return 'coverage'
    return issue.get('report_channel', 'review')


def _model_scope(issue, state):
    if issue.get('model_id'):
        return (issue['model_id'],)
    docs = {m['id'] for m in state['models'] if m['model_type'] == issue['model_type']}
    refs = {ref['document_id'] for ref in issue['evidence']} & docs
    if len(refs) == 1:
        return tuple(refs)
    return tuple(sorted(issue.get('scope_model_ids') or refs or docs))


def _signature(issue, obligation):
    if not obligation:
        return ('record', issue['expectation_id'] or issue['issue_id'])
    exp = obligation.get('expectation')
    if exp:
        return ('expectation', exp['rule'], key(exp['subject']['kind']), key(exp['subject']['name']),
                key(exp['target']['kind']), key(exp['target']['name']), exp['value'], key(exp['context']))
    part = issue.get('failure_part')
    trigger = _trigger(obligation)
    if part in ('trigger', 'branch') and trigger:
        return (part, trigger, key(obligation['condition']))
    return (obligation['kind'], key(obligation['text']), trigger, key(obligation['condition']))


def _trigger(obligation):
    text = obligation['trigger']
    if not text and obligation['kind'] in ('action','capability','interaction','process_step','state_transition'):
        text = obligation['text']
    return key(text)


def _attribute_signature(obligation, approved):
    exp = obligation.get('expectation')
    if exp:
        candidates = [exp] if exp['rule']=='attribute' else []
    else:
        text = obligation['text'].casefold()
        candidates = [e for e in approved if all(
            e[field]['name'] and re.search(r'(?<![a-z0-9_])'+re.escape(e[field]['name'].casefold())+
                                          r'(?![a-z0-9_])',text)
            for field in ('subject','target'))]
    if len(candidates)==1:
        e = candidates[0]
        return ('attribute',key(e['subject']['name']),key(e['target']['name']))
    return None


def _linked_state_entry(issue, obligation, roots):
    if not obligation or issue['result'] not in ('Missing', 'Uncertain'):
        return None
    matched = []
    for root, claim in roots:
        if root['issue_id'] == issue['issue_id']:
            continue
        if obligation['id'] in claim.get('dependency_ids', []) and issue['result'] == 'Missing':
            if issue.get('failure_part') in (None, '', 'trigger'):
                matched.append(root)
        elif (obligation['kind'] in ('condition', 'precondition')
              and claim['id'] in obligation.get('context_of', [])
              and (issue['result'] == 'Missing' or (issue['model_element_ids']
                   and set(issue['model_element_ids']) <= set(root['model_element_ids'])))):
            matched.append(root)
        elif (issue['result'] == 'Uncertain' and obligation['kind'] == 'state_transition'
              and issue['model_element_ids']
              and set(issue['model_element_ids']) <= set(root['model_element_ids'])):
            matched.append(root)
    return matched[0] if len(matched) == 1 else None


def summarize_results(state):
    """Only combine records with a common requirement, file and repair target."""
    obligations = {o['id']: o for o in state.get('obligations', [])}
    attributes = {r['id']: [e for e in r['expectations'] if e['rule']=='attribute' and e['review_status']=='Confirmed']
                  for r in state['requirements']}
    trigger_conditions = {}
    state_entries = {}
    for issue in state['issues']:
        obligation = obligations.get(issue.get('obligation_id'))
        if obligation and issue['result'] == 'Missing' and (issue.get('repair_target') or [])[:1] == ['state-entry']:
            scope = _model_scope(issue, state)
            if len(scope) == 1:
                state_entries.setdefault((issue['requirement_id'], scope), []).append((issue, obligation))
        if obligation and issue['result']=='Missing' and issue.get('failure_part')=='trigger':
            ident = (issue['requirement_id'],issue['model_type'],_model_scope(issue,state),_trigger(obligation))
            trigger_conditions.setdefault(ident,set()).add(key(obligation['condition']))
    groups = {}
    for issue in state['issues']:
        channel = report_channel(issue)
        scope = _model_scope(issue, state)
        origin = issue['requirement_id']
        obligation = obligations.get(issue.get('obligation_id'))
        signature = _signature(issue, obligation)
        group_key = (channel, issue['result'], issue['model_type'], scope, origin, signature)
        if obligation and obligation['kind']=='attribute' and issue['result']=='Missing':
            target = _attribute_signature(obligation,attributes.get(origin,[]))
            if target:
                group_key = (channel,issue['result'],issue['model_type'],scope,origin,target)
        if obligation and issue.get('failure_part')=='trigger' and issue['result']=='Missing':
            trigger = _trigger(obligation)
            ident = (origin,issue['model_type'],scope,trigger)
            conditions = trigger_conditions[ident]
            if trigger and '' in conditions and len(conditions)<=2:
                group_key = (channel,issue['result'],issue['model_type'],scope,origin,'missing_trigger',trigger)
        if (origin and issue['model_type']=='UseCaseDiagram' and issue['result']=='Missing'
                and issue.get('failure_part')=='structure' and issue.get('suggestion','').strip()):
            group_key = (channel,'Missing','UseCaseDiagram',scope,origin,
                         'same_use_case_repair',issue['suggestion'].strip())
        if channel=='defect' and issue.get('repair_target'):
            group_key = (channel, issue['result'], issue['model_type'], scope, digest(issue['repair_target']))
        if channel not in ('defect', 'review') or len(scope) != 1:
            group_key = (channel, issue['issue_id'])
        if issue['model_type'] == 'StateMachineDiagram':
            root = _linked_state_entry(issue, obligation, state_entries.get((origin, scope), []))
            if root:
                group_key = ('defect', 'Missing', issue['model_type'], scope, digest(root['repair_target']))
        groups.setdefault(group_key, []).append(issue)
    items = []
    for group_key, members in groups.items():
        primary = max(members, key=lambda i: ((i.get('repair_target') or [])[:1] == ['state-entry'],
                                               i['review_status'] == 'Confirmed', bool(i.get('suggestion')),
                                               bool(i.get('obligation_id')),
                                               len(i['model_element_ids']), i['confidence']))
        raw_ids = list(dict.fromkeys(i['issue_id'] for i in members))
        refs = {(r['document_id'], r['start_line'], r['end_line'], r['quote']): r
                for i in members for r in i['evidence']}
        elements = list(dict.fromkeys(ident for i in members for ident in i['model_element_ids']))
        items.append({**primary, 'channel': report_channel(primary),
                      'finding_id': sid('FIND-', *group_key), 'record_ids': raw_ids,
                      'requirement_ids': list(dict.fromkeys(i['requirement_id'] for i in members if i['requirement_id'])),
                      'evidence': list(refs.values()), 'model_element_ids': elements})
    counts = Counter(i['channel'] for i in items)
    return {'items': items, 'counts': {k: counts[k] for k in ('defect', 'review', 'coverage', 'verified')},
            'record_count': len(state['issues'])}
