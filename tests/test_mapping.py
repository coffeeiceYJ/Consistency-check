import unittest
from copy import deepcopy

from helpers import fixture, QueueClient
from consistency_check.contracts import ContractError, LINKS, APPLICABILITIES, validate
from consistency_check.mapping import (Normalizer, retrieve, analyze_applicability,
    map_requirements, _verify_links, review_mapping, review_applicability, judge_mapping_tasks)
from consistency_check.providers import StageRunner, LexicalEmbedder
from consistency_check.vendor.model_client import ModelError


class MappingTests(unittest.TestCase):
    def mapping_tasks(self):
        state=fixture();model=state['models'][0]
        requirements=[{**deepcopy(state['requirements'][0]),'id':f'BATCH-{i}'} for i in range(4)]
        tasks=[(r,retrieve(r,model,LexicalEmbedder(),k=5,threshold=-1)) for r in requirements]
        return state,model,tasks

    def mapping_client(self,threshold=None,invent=False):
        class Client:
            def __init__(self):self.requests=[]
            def complete(self,system,payload):
                data=payload['input'];self.requests.append(deepcopy(data))
                count=sum(len(t['candidates']) for t in data['tasks'])
                if threshold is not None and count>threshold:
                    raise ModelError('private response','truncated_output',finish_reason='length')
                rows=[{'requirement_id':t['requirement']['id'],'candidate_element_id':c['element']['id'],
                    'is_related':True,'relation_type':'realizes','reason':'职责相关','confidence':.8}
                    for t in data['tasks'] for c in t['candidates']]
                if invent:rows[0]['candidate_element_id']='unselected-endpoint'
                return {'links':rows}
        return Client()

    def test_mapping_batches_preserve_selected_pairs_and_bind_exact_sources(self):
        state,model,tasks=self.mapping_tasks();client=self.mapping_client()
        links=judge_mapping_tasks(tasks,model,state['documents'],StageRunner(client))
        expected={(r['id'],c['element_id']) for r,cs in tasks for c in cs}
        self.assertEqual({(l['requirement_id'],l['candidate_element_id']) for l in links},expected)
        self.assertTrue(all(sum(len(t['candidates']) for t in p['tasks'])<=15 for p in client.requests))
        self.assertTrue(all('evidence' not in c['element'] for p in client.requests for t in p['tasks'] for c in t['candidates']))
        self.assertTrue(all(l['model_id']==model['id'] and l['review_status']=='Pending' for l in links))
        for r,cs in tasks:_verify_links({'links':[l for l in links if l['requirement_id']==r['id']]},r,model,cs,state['documents'])

    def test_mapping_splits_truncated_batches_and_rejects_unselected_ids(self):
        state,model,tasks=self.mapping_tasks();client=self.mapping_client(threshold=3)
        links=judge_mapping_tasks(tasks,model,state['documents'],StageRunner(client))
        self.assertEqual(len(links),sum(len(cs) for _,cs in tasks))
        client=self.mapping_client(invent=True)
        with self.assertRaisesRegex(ContractError,'selected requirement/candidate'):
            judge_mapping_tasks(tasks,model,state['documents'],StageRunner(client,retries=0))
    def applicability_client(self, threshold=None):
        class Client:
            def __init__(self):self.requests=[]
            def complete(self, system, payload):
                data=payload['input'];self.requests.append(deepcopy(data))
                pairs=len(data['requirements'])*len(data['model_types'])
                if threshold is not None and pairs>threshold:
                    raise ModelError('private truncated content','truncated_output',finish_reason='length')
                return {'applicabilities':[{'requirement_id':r['id'],'model_type':mt,'applicability':'Applicable',
                    'reason':'职责相关'}
                    for r in data['requirements'] for mt in data['model_types']]}
        return Client()

    def test_applicability_batches_cover_all_65_pairs_exactly_once(self):
        state=fixture();requirements=[{**deepcopy(state['requirements'][0]),'id':f'R-{i}'} for i in range(13)]
        types=[m['model_type'] for m in state['models']];client=self.applicability_client()
        rows=analyze_applicability(requirements,types,state['documents'],StageRunner(client))
        pairs=[(a['requirement_id'],a['model_type']) for a in rows]
        self.assertEqual(len(pairs),65);self.assertEqual(len(set(pairs)),65)
        self.assertTrue(all(len(request['requirements'])*len(request['model_types'])<=15 for request in client.requests))
        self.assertTrue(all('expectations' not in r for request in client.requests for r in request['requirements']))
        self.assertTrue(all(a['review_status']=='Pending' for a in rows))
        source={r['id']:r['source'] for r in requirements}
        self.assertTrue(all(a['evidence']==source[a['requirement_id']] for a in rows))
        self.assertIsNot(rows[0]['evidence'],requirements[0]['source'])

    def test_applicability_splits_truncation_instead_of_repeating_same_request(self):
        state=fixture();requirements=[{**deepcopy(state['requirements'][0]),'id':f'R-{i}'} for i in range(4)]
        types=[m['model_type'] for m in state['models']];client=self.applicability_client(threshold=3)
        runner=StageRunner(client)
        rows=analyze_applicability(requirements,types,state['documents'],runner)
        self.assertEqual(len(rows),20)
        signatures=[(tuple(r['id'] for r in p['requirements']),tuple(p['model_types'])) for p in client.requests]
        self.assertEqual(len(signatures),len(set(signatures)))
        self.assertTrue(any(a.get('event')=='llm_batch_split' for a in runner.audit))

    def test_single_pair_truncation_fails_without_inventing_output(self):
        state=fixture();client=self.applicability_client(threshold=0)
        with self.assertRaisesRegex(ContractError,'长度上限'):
            analyze_applicability(state['requirements'][:1],['UseCaseDiagram'],state['documents'],StageRunner(client))
        self.assertEqual(len(client.requests),1)

    def test_applicability_rejects_missing_duplicate_or_invented_pairs(self):
        state=fixture();r=state['requirements'][0]
        row={'requirement_id':r['id'],'model_type':'UseCaseDiagram','applicability':'Applicable','reason':'职责相关'}
        invalid=[[],[row,row],[{**row,'requirement_id':'invented'}],[{**row,'model_type':'ClassDiagram'}],
                 [{**row,'evidence':r['source']}]]
        for rows in invalid:
            with self.subTest(rows=rows):
                client=QueueClient({'applicabilities':deepcopy(rows)})
                with self.assertRaises(ContractError):
                    analyze_applicability([r],['UseCaseDiagram'],state['documents'],StageRunner(client,retries=0))
                self.assertEqual(len(client.requests),1)

    def test_typed_synonyms_are_explicit_and_preserve_original(self):
        normalizer=Normalizer([{'canonical':'Reservation','aliases':['Booking','Room Reservation'],
                               'concept_type':'business_object','review_status':'Confirmed'}])
        self.assertEqual(normalizer.normalize('Booking','class'),'Reservation')
        self.assertEqual(normalizer.normalize('Booking','actor'),'Booking')
        element={'name':'Booking','kind':'class','properties':{}}
        rep=normalizer.representation(element)
        self.assertEqual(rep['original_name'],'Booking')
        self.assertEqual(element['name'],'Booking')
        self.assertNotEqual(normalizer.normalize('Book','class'),'Reservation')
        with self.assertRaises(ContractError):
            Normalizer([{'canonical':'A','aliases':['same'],'concept_type':'actor','review_status':'Confirmed'},
                        {'canonical':'B','aliases':['same'],'concept_type':'actor','review_status':'Confirmed'}])

    def test_true_top_k_threshold_and_parameter_validation(self):
        state=fixture();model=deepcopy(state['models'][0]);model['elements']=model['elements'][:4]
        class Fixed:
            def embed(self,texts):
                return [[1,0],[1,0],[.8,.6],[0,1],[-1,0]]
        rows=retrieve(state['requirements'][0],model,Fixed(),k=2,threshold=.5)
        self.assertEqual(len(rows),2)
        self.assertEqual([r['element_id'] for r in rows],[e['id'] for e in model['elements'][:2]])
        self.assertEqual(len(retrieve(state['requirements'][0],model,Fixed(),k=4,threshold=.9)),1)
        for k,threshold in [(0,.5),(True,.5),(1,float('nan')),(1,2)]:
            with self.assertRaises(ContractError):retrieve(state['requirements'][0],model,Fixed(),k,threshold)

    def test_applicability_does_not_depend_on_retrieval(self):
        state=fixture();r=state['requirements'][0]
        rows=analyze_applicability([r],['UseCaseDiagram','StateMachineDiagram'],state['documents'])
        self.assertEqual(rows[0]['applicability'],'Applicable')
        self.assertEqual(rows[1]['applicability'],'Uncertain')
        self.assertNotIn('Not Applicable',[a['applicability'] for a in rows])

    def test_each_model_retrieval_is_separate_and_bounded(self):
        state=fixture();map_requirements(state,LexicalEmbedder())
        index={m['id']:{e['id'] for e in m['elements']} for m in state['models']}
        for row in state['retrievals']:
            self.assertLessEqual(len(row['candidates']),state['config']['top_k'])
            self.assertTrue({c['element_id'] for c in row['candidates']}<=index[row['model_id']])
        self.assertTrue(all(l['review_status']=='Pending' for l in state['mappings']))

    def test_mapping_cannot_invent_unselected_element_or_wrong_requirement(self):
        state=fixture();map_requirements(state,LexicalEmbedder())
        link=deepcopy(state['mappings'][0]);r=next(r for r in state['requirements'] if r['id']==link['requirement_id'])
        model=next(m for m in state['models'] if m['id']==link['model_id'])
        candidates=[{'element_id':link['candidate_element_id']}]
        _verify_links({'links':[link]},r,model,candidates,state['documents'])
        for bad in [{**link,'candidate_element_id':'INVENTED'},{**link,'requirement_id':'wrong'},
                    {**link,'model_type':'ActivityDiagram'},{**link,'evidence':[dict(link['evidence'][0],quote='invented')]}]:
            with self.assertRaises(ContractError):_verify_links({'links':[bad]},r,model,candidates,state['documents'])

    def test_live_judge_receives_only_selected_candidates_and_many_to_many_links(self):
        state=fixture();state['requirements']=state['requirements'][:2];state['models']=state['models'][:1]
        state['config']['threshold']=-1;state['config']['top_k']=2
        class Judge:
            def __init__(self): self.candidate_sizes=[]
            def complete(self,system,payload):
                data=payload['input']
                if 'model_types' in data:
                    return {'applicabilities':[{'requirement_id':r['id'],'model_type':mt,'applicability':'Applicable',
                        'reason':'functional goal'} for r in data['requirements'] for mt in data['model_types']]}
                self.candidate_sizes.extend(len(task['candidates']) for task in data['tasks'])
                return {'links':[{'requirement_id':task['requirement']['id'],
                    'candidate_element_id':c['element']['id'],'is_related':True,'relation_type':'realizes','reason':'test double',
                    'confidence':.8} for task in data['tasks'] for c in task['candidates']]}
        judge=Judge();map_requirements(state,LexicalEmbedder(),StageRunner(judge))
        self.assertEqual(judge.candidate_sizes,[2,2])
        self.assertEqual(len(state['mappings']),4)
        self.assertTrue(all(l['review_status']=='Pending' for l in state['mappings']))
        self.assertTrue(all(a['review_status']=='Pending' for a in state['applicabilities']))

    def test_manual_mapping_and_applicability_reviews(self):
        state=fixture();map_requirements(state,LexicalEmbedder());link=state['mappings'][0]
        review_mapping(state,link['requirement_id'],link['candidate_element_id'],'Confirmed',False)
        self.assertFalse(link['is_related']);self.assertEqual(link['review_status'],'Confirmed')
        review_applicability(state,'R001','UseCaseDiagram','Not Applicable')
        a=next(a for a in state['applicabilities'] if a['requirement_id']=='R001' and a['model_type']=='UseCaseDiagram')
        self.assertEqual(a['applicability'],'Not Applicable')

    def test_related_message_cannot_cite_only_lifeline_declaration(self):
        state=fixture();model=next(m for m in state['models'] if m['model_type']=='SequenceDiagram')
        r=state['requirements'][0];message=next(e for e in model['elements'] if e['kind']=='message')
        endpoint=next(e for e in model['elements'] if e['id']==message['properties']['source'])
        link={'requirement_id':r['id'],'model_id':model['id'],'model_type':model['model_type'],
            'candidate_element_id':message['id'],'is_related':True,'relation_type':'realizes','reason':'test',
            'evidence':r['source']+endpoint['evidence'],'confidence':.8,'review_status':'Pending'}
        with self.assertRaisesRegex(ContractError,'selected element itself'):
            _verify_links({'links':[link]},r,model,[{'element_id':message['id']}],state['documents'])
