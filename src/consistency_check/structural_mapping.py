"""Per-obligation retrieval over graph-enriched elements and bounded link judgments."""
import math
import re
from collections import deque
from copy import deepcopy

from .contracts import ContractError, TEXT, STRINGS, BOOL, NUMBER, obj, arr, confirmed_requirements, verify_sources
from .mapping import Normalizer, cosine, summarize_obligation_mappings
from .obligations import ANALYSIS_VERSION, project_obligations
from .model_scope import apply_business_scope
from .providers import StageFailure, validate_vectors
from .store import log

LINK_DECISIONS=obj(links=arr(obj(projection_id=TEXT,candidate_element_id=TEXT,
    is_related=BOOL,relation_type=TEXT,reason=TEXT,confidence=NUMBER)))
for field in ('subject_element_ids','target_element_ids'):
    LINK_DECISIONS['properties']['links']['items']['properties'][field] = STRINGS


def structural_context(model,element_ids,limit=16):
    """One incident relation hop, with endpoint/owner/fragment identities.

    Context elements never become mapping candidates unless independently selected.
    """
    index={e['id']:e for e in model['elements']};selected=set(element_ids)
    if not selected<=index.keys() or type(limit) is not int or limit<1:
        raise ContractError('Invalid structural context selection or limit')
    related=set(selected)
    for ident in selected:
        p=index[ident]['properties']
        related.update(p.get(k) for k in ('source','target','owner'))
        related.update(c['id'] for c in p.get('contexts',[]))
    for e in model['elements']:
        p=e['properties'];ends={p.get(k) for k in ('source','target','owner')}
        if selected & ends:
            related.add(e['id']);related.update(ends)
    order=[e for e in model['elements'] if e['id'] in selected]
    order.extend(e for e in model['elements'] if e['id'] in related and e['id'] not in selected)
    return {'elements':[{**deepcopy(e),'context_only':e['id'] not in selected} for e in order[:limit]],
            'truncated':len(order)>limit,'selected_element_ids':sorted(selected)}


def _tokens(text):
    text=re.sub(r'([a-z])([A-Z])',r'\1 \2',text)
    return set(re.findall(r'[a-z0-9]+|[\u3400-\u9fff]',text.casefold()))


def _element_text(element,model,normalizer):
    context=structural_context(model,[element['id']],12)
    descriptions=[]
    for e in context['elements']:
        p=e['properties'];rep=normalizer.representation(e)['text']
        descriptions.append(rep+' '+str(p.get('order',''))+' '+
            ' '.join(str(c.get(k,'')) for c in p.get('contexts',[]) for k in ('guard','subtype','branch')))
    return ' | '.join(descriptions)


def retrieve_projections(projections,obligations,model,embedder,k=5,threshold=.15,normalizer=None):
    if type(k) is not int or not 1<=k<=100:raise ContractError('top_k must be an integer from 1 to 100')
    if type(threshold) not in (int,float) or not math.isfinite(threshold) or not -1<=threshold<=1:
        raise ContractError('threshold must be finite and between -1 and 1')
    normalizer=normalizer or Normalizer();by_id={o['id']:o for o in obligations}
    representations=[_element_text(e,model,normalizer) for e in model['elements']]
    queries=[]
    for p in projections:
        o=by_id[p['obligation_id']];exp=o['expectation']
        terms=[exp['subject']['name'],exp['target']['name'],exp['value'],exp['rule']] if exp else []
        queries.append(' '.join([o['text'],o['condition'],o['trigger'],o['actor'],*o['business_objects'],
            p['responsibility'],*terms]))
    if not queries:return []
    if not representations:return [{**p,'candidates':[]} for p in projections]
    vectors=validate_vectors(embedder.embed(queries+representations),len(queries)+len(representations))
    output=[]
    for p,query,vector in zip(projections,queries,vectors):
        o=by_id[p['obligation_id']];wanted=_tokens(o['trigger']+' '+o['condition'])
        scored=[]
        for e,rep,v in zip(model['elements'],representations,vectors[len(queries):]):
            if e['kind'] not in p['element_kinds']:continue
            similarity=cosine(vector,v)
            if similarity<threshold:continue
            structure=len(wanted&_tokens(rep))/max(1,len(wanted)) if wanted else 0.
            score=similarity+.15*structure
            scored.append({'element_id':e['id'],'similarity':similarity,'structural_score':structure,
                'ranking_score':score,'original_name':e['name'],
                'normalized_name':normalizer.normalize(e['name'],e['kind']),'text':rep})
        scored.sort(key=lambda c:(-c['ranking_score'],c['element_id']))
        output.append({**p,'candidates':scored[:k]})
    return output


def judge_obligation_pairs(retrievals,obligations,model,documents,runner):
    obs={o['id']:o for o in obligations};index={e['id']:e for e in model['elements']}
    projections={p['id']:p for p in retrievals}
    pairs=[(p['id'],c) for p in retrievals for c in p['candidates']]
    if len({(p,c['element_id']) for p,c in pairs})!=len(pairs):raise ContractError('Duplicate obligation mapping pairs')
    batches=deque(pairs[i:i+15] for i in range(0,len(pairs),15));links=[]
    while batches:
        batch=batches.popleft();tasks={}
        for pid,c in batch:
            p=projections[pid];o=obs[p['obligation_id']];e=index[c['element_id']]
            task=tasks.setdefault(pid,{'projection_id':pid,'responsibility':p['responsibility'],
                'obligation':{k:deepcopy(o[k]) for k in ('id','kind','text','actor','condition','trigger','business_objects','expectation')},'candidates':[]})
            context=structural_context(model,[e['id']])
            task['candidates'].append({'element':{k:deepcopy(e[k]) for k in ('id','kind','name','properties')},
                'similarity':round(c['similarity'],5),'structural_score':round(c['structural_score'],5),
                'context':{**context,'elements':[{k:v for k,v in x.items() if k!='evidence'} for x in context['elements']]}})
        expected={(pid,c['element_id']) for pid,c in batch}
        def verify(data):
            actual=[(l['projection_id'],l['candidate_element_id']) for l in data['links']]
            if len(actual)!=len(expected) or set(actual)!=expected:
                raise ContractError('Mapping must judge exactly the selected obligation/candidate pairs')
        try:
            data=runner.run('obligation_mapping',{'model_type':model['model_type'],'tasks':list(tasks.values())},LINK_DECISIONS,verify)
        except StageFailure as error:
            if error.diagnostic.get('failure_kind')!='truncated_output' or len(batch)==1:raise
            mid=len(batch)//2;batches.extendleft(reversed([batch[:mid],batch[mid:]]))
            log({'audit':runner.audit},'llm_batch_split',stage='obligation_mapping',pairs=len(batch));continue
        for decision in data['links']:
            p=projections[decision['projection_id']];o=obs[p['obligation_id']];e=index[decision['candidate_element_id']]
            context = structural_context(model,[e['id']])['elements']
            allowed_ids = {x['id'] for x in context}
            for field in ('subject_element_ids','target_element_ids'):
                if not set(decision.get(field,[])) <= allowed_ids:
                    decision.pop(field,None)
            refs=o['evidence']+[a for x in context for a in x['evidence']]
            refs=list({(a['document_id'],a['start_line'],a['end_line'],a['quote']):deepcopy(a) for a in refs}.values())
            verify_sources(refs,documents)
            links.append({**decision,'requirement_id':o['requirement_id'],'obligation_id':o['id'],
                'model_id':model['id'],'model_type':model['model_type'],'evidence':refs,'review_status':'Pending'})
    return links


def map_obligations(state,embedder,runner=None,model_types=None):
    types=set(model_types or [m['model_type'] for m in state['models']])
    requirements={r['id']:r for r in confirmed_requirements(state)}
    if not requirements:raise ContractError('No confirmed requirements')
    obligations=state['obligations'];obs={o['id']:o for o in obligations}
    prior_apps={(a['requirement_id'],a['model_type']):a for a in state['applicabilities'] if a['review_status']=='Confirmed'}
    projections=project_obligations(obligations,types)
    for p in projections:
        override=prior_apps.get((p['requirement_id'],p['model_type']))
        if override and override['applicability'] in ('Not Applicable','Uncertain'):
            p['applicability']=override['applicability'];p['decision_origin']='human_requirement_override'
    apply_business_scope(state, projections, obs, prior_apps, types, runner)
    prior={(l['obligation_id'],l['model_id'],l['candidate_element_id']):l
           for l in state.get('obligation_mappings',[]) if l['review_status']!='Pending'}
    for name in ('obligation_applicabilities','obligation_mappings','retrievals','mappings','applicabilities'):
        state[name]=[x for x in state.get(name,[]) if x['model_type'] not in types]
    state['obligation_applicabilities'].extend(projections)
    normalizer=Normalizer(state['synonyms']);links=[]
    for model in state['models']:
        if model['model_type'] not in types:continue
        ps=[p for p in projections if p['model_type']==model['model_type'] and p['applicability']=='Applicable'
            and (not model['requirement_ids'] or p['requirement_id'] in model['requirement_ids'])
            and ('model_scopes' not in p or any(
                row['model_id']==model['id'] and row['scope'] in ('Required','Optional') for row in p['model_scopes']))]
        retrievals=retrieve_projections(ps,obligations,model,embedder,state['config']['top_k'],state['config']['threshold'],normalizer)
        index={e['id']:e for e in model['elements']}
        for p in retrievals:
            state['retrievals'].append({'requirement_id':p['requirement_id'],'obligation_id':p['obligation_id'],
                'projection_id':p['id'],'responsibility':p['responsibility'],'model_id':model['id'],'model_type':model['model_type'],
                'provider':embedder.name,'top_k':state['config']['top_k'],'threshold':state['config']['threshold'],
                'candidate_count':len(p['candidates']),'total_elements':len(model['elements']),'candidates':p['candidates']})
        if runner:
            proposed=judge_obligation_pairs(retrievals,obligations,model,state['documents'],runner)
        else:
            proposed=[]
            for p in retrievals:
                o=obs[p['obligation_id']];exp=o['expectation']
                terms=([exp['subject']['name'],exp['target']['name']] if exp else [o['text']])+o['business_objects']
                for c in p['candidates']:
                    e=index[c['element_id']];exact=any(t and normalizer.equal(e['name'],t,e['kind']) for t in terms)
                    proposed.append({'projection_id':p['id'],'obligation_id':o['id'],'requirement_id':o['requirement_id'],
                        'model_id':model['id'],'model_type':model['model_type'],'candidate_element_id':e['id'],
                        'is_related':exact,'relation_type':'exact_name' if exact else 'unjudged',
                        'reason':'离线结构候选，未执行语义关联判断','confidence':1. if exact else 0.,
                        'evidence':deepcopy(o['evidence']+e['evidence']),'review_status':'Pending'})
        for l in proposed:
            old=prior.get((l['obligation_id'],l['model_id'],l['candidate_element_id']))
            if old:l=deepcopy(old)
            links.append(l)
    state['obligation_mappings'].extend(links)
    state['mappings'].extend(summarize_obligation_mappings(links))
    for r in requirements.values():
        for mt in sorted(types):
            relevant=[p for p in projections if p['requirement_id']==r['id'] and p['model_type']==mt]
            statuses={p['applicability'] for p in relevant}
            status='Applicable' if 'Applicable' in statuses else 'Uncertain' if 'Uncertain' in statuses else 'Not Applicable'
            state['applicabilities'].append(prior_apps.get((r['id'],mt),{'requirement_id':r['id'],'model_type':mt,
                'applicability':status,'reason':'结合各项检查义务的 UML 职责和当前模型业务范围汇总',
                'evidence':deepcopy(r['source']),'review_status':'Confirmed' if not runner and any(
                    e['model_type']==mt and e['review_status']=='Confirmed' for e in r['expectations']) else 'Pending'}))
    log(state,'mapping_completed',model_types=sorted(types),mode='live' if runner else 'offline-lexical',
        analysis_version=ANALYSIS_VERSION,obligation_pairs=len(links))
