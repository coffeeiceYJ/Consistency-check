import unittest
from copy import deepcopy

from helpers import fixture, QueueClient
from consistency_check.contracts import ContractError, MODEL_TYPES
from consistency_check.obligations import build_obligations, project_obligations, verify_extraction, extraction_input
from consistency_check.providers import StageRunner
from consistency_check.store import invalidate


class ObligationTests(unittest.TestCase):
    def requirement(self):
        state=fixture();r=deepcopy(state['requirements'][0])
        r.update(id='CANCEL',text='用户取消预约后，时间段重新开放。',action='取消预约',
                 preconditions=[],postconditions=['时间段重新开放'],conditions=[],constraints=[],expectations=[],
                 business_objects=[])
        doc=deepcopy(state['documents'][0]);doc['text']=r['text']
        r['source']=[{'document_id':doc['id'],'start_line':1,'end_line':1,'quote':doc['text']}]
        r['original_text']=doc['text'];state['documents']=[doc];state['requirements']=[r]
        return state,r

    def response(self):
        return {'requirements':[{'requirement_id':'CANCEL','facets':[
            {'kind':'action','text':'取消预约','condition':'','trigger':'','source_ids':['S001'],'covers':['action']},
            {'kind':'postcondition','text':'时间段重新开放','condition':'','trigger':'取消预约','source_ids':['S001'],'covers':['postconditions:0']}
        ]}]}

    def test_decomposes_action_and_outcome_with_stable_source_bound_ids(self):
        state,r=self.requirement();client=QueueClient(self.response())
        rows=build_obligations(state,StageRunner(client))
        action=next(o for o in rows if o['kind']=='action');outcome=next(o for o in rows if o['kind']=='postcondition')
        self.assertNotEqual(action['id'],outcome['id']);self.assertIn(action['id'],outcome['dependency_ids'])
        self.assertEqual(outcome['evidence'],r['source'])
        self.assertEqual(build_obligations(state,StageRunner(QueueClient())),rows)
        self.assertEqual(len(client.requests),1)
        self.assertNotIn('models',client.requests[0][1]['input'])
        self.assertEqual(state['requirements'],[r])

    def test_rejects_invented_sources_unsupported_text_and_missing_field_coverage(self):
        state,r=self.requirement();payload=extraction_input([r])
        bad=[]
        x=self.response();x['requirements'][0]['facets'][0]['source_ids']=['foreign'];bad.append(x)
        x=self.response();x['requirements'][0]['facets'][1]['text']='自动扣款';bad.append(x)
        x=self.response();x['requirements'][0]['facets'].pop();bad.append(x)
        for response in bad:
            with self.subTest(response=response),self.assertRaises(ContractError):
                verify_extraction(response,payload,state['documents'])

    def test_reviewed_paraphrases_use_the_parent_original_citation(self):
        state,r=self.requirement()
        r['action']='撤销预订'
        r['postconditions']=['时段恢复可用']
        data=self.response()
        action,outcome=data['requirements'][0]['facets']
        action['text']='撤销预订'
        outcome.update(text='时段恢复可用',trigger='撤销预订')
        rows=build_obligations(state,StageRunner(QueueClient(data),retries=0))
        self.assertEqual([o['text'] for o in rows],['撤销预订','时段恢复可用'])
        self.assertTrue(all(o['evidence']==r['source'] for o in rows))

    def test_unverified_generated_text_is_discarded_after_bounded_retries(self):
        state,r=self.requirement()
        data=self.response()
        data['requirements'][0]['facets'][1]['text']='自动扣款'
        runner=StageRunner(QueueClient(data,data,data))
        rows=build_obligations(state,runner)
        self.assertEqual(runner.calls,1)
        self.assertEqual([o['text'] for o in rows],[r['action'],r['postconditions'][0]])
        self.assertTrue(all(o['origin']=='reviewed_field_fallback' and o['evidence']==r['source'] for o in rows))

    def test_unrecognized_field_label_uses_only_reviewed_fields_on_fallback(self):
        state,r=self.requirement()
        data=self.response()
        data['requirements'][0]['facets'][1]['covers']=['postcondition']
        rows=build_obligations(state,StageRunner(QueueClient(data),retries=0))
        self.assertEqual([o['text'] for o in rows],[r['action'],r['postconditions'][0]])

    def test_keeps_valid_supplements_and_retries_only_bad_parent(self):
        state, r = self.requirement()
        other = {**deepcopy(r),'id':'OTHER'}
        state['requirements'].append(other)
        good = self.response()['requirements'][0]
        bad = dict(requirement_id='OTHER',facets=[{'kind':'invalid'}])
        recovered = dict(requirement_id='OTHER',facets=[])
        client = QueueClient({'requirements':[good,bad]}, {'requirements':[recovered]})
        rows = build_obligations(state, StageRunner(client))
        self.assertEqual([[req['id'] for req in request['input']['requirements']]
                          for _,request in client.requests],[['CANCEL','OTHER'],['OTHER']])
        self.assertEqual({row['requirement_id'] for row in rows},{'CANCEL','OTHER'})
        self.assertTrue(all(row['trigger']=='用户取消预约后'
                            for row in rows if row['kind']=='postcondition'))

    def test_attribute_and_postcondition_have_distinct_diagram_responsibilities(self):
        state,_=self.requirement();rows=build_obligations(state)
        attribute={**deepcopy(rows[0]),'id':'ATTRIBUTE','kind':'attribute','expectation':None}
        rows.append(attribute);projections=project_obligations(rows,MODEL_TYPES)
        attrs=[p for p in projections if p['obligation_id']=='ATTRIBUTE']
        self.assertEqual([p['model_type'] for p in attrs if p['applicability']=='Applicable'],['ClassDiagram'])
        outcome=next(o for o in rows if o['kind']=='postcondition')
        p=next(p for p in projections if p['obligation_id']==outcome['id'] and p['model_type']=='UseCaseDiagram')
        self.assertEqual(p['applicability'],'Not Applicable')

    def test_requirement_edit_invalidates_obligations_and_rejected_requirements_are_excluded(self):
        state,r=self.requirement();build_obligations(state)
        invalidate(state,requirements_changed=True)
        self.assertEqual(state['obligations'],[])
        r['review_status']='Rejected';self.assertEqual(build_obligations(state),[])
