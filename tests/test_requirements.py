import unittest
from copy import deepcopy

from helpers import fixture, QueueClient
from consistency_check.contracts import ContractError, citation, all_steps
from consistency_check.requirements import (extract, build_artifacts, verify_requirements,
    scenarios_from_ucs, verify_candidates, review_candidate, review_requirement,
    merge_candidates, make_document, edit_object, edit_requirement, verify_artifacts,
    analyze_candidate_relations)
from consistency_check.providers import StageRunner
from consistency_check.store import new_state
from consistency_check.report import create_feedback, resolve_feedback


class RequirementTests(unittest.TestCase):
    def test_llm_extraction_preserves_sources_and_forces_pending(self):
        source = fixture()
        state = new_state()
        docs = [source['documents'][0]]
        data = {'requirements':deepcopy(source['requirements'][:2])}
        rows = extract(state, docs, StageRunner(QueueClient(data)))
        self.assertEqual([r['id'] for r in rows],['R001','R002'])
        self.assertTrue(all(r['review_status']=='Pending' for r in rows))
        self.assertTrue(all(e['review_status']=='Pending' for r in rows for e in r['expectations']))
        self.assertEqual(rows[0]['original_text'],source['requirements'][0]['original_text'])
        self.assertEqual(rows[0]['source'][0]['start_line'],1)
        with self.assertRaises(ContractError):
            extract(state, docs, StageRunner(QueueClient(data)))

    def test_invented_original_or_duplicate_ids_rejected(self):
        state = fixture()
        row = deepcopy(state['requirements'][0])
        row['original_text']='not in source'
        with self.assertRaises(ContractError):
            verify_requirements({'requirements':[row]},state['documents'])
        row = state['requirements'][0]
        with self.assertRaises(ContractError):
            verify_requirements({'requirements':[row,row]},state['documents'])

    def test_three_flow_scenarios_and_source_trace(self):
        state = fixture()
        scenarios = scenarios_from_ucs(state['use_cases'])
        self.assertEqual({s['flow_type'] for s in scenarios},{'Basic','Alternative','Exception'})
        self.assertTrue(all(s['use_case_id']=='UCS-RESERVE' for s in scenarios))
        self.assertEqual(len(scenarios),3)
        self.assertIn('FinalAvailabilityCheck',next(s for s in scenarios if s['flow_type']=='Basic')['steps'])

    def candidate(self,state):
        return {'id':'CAND-1','text':'预约时长必须大于零。','source_use_case':state['use_cases'][0]['id'],
            'related_test_scenario':state['scenarios'][0]['id'], 'reasoning':'边界条件尚未明确',
            'evidence':state['requirements'][0]['source'], 'confidence':.75, 'review_status':'Pending'}

    def test_test_review_generates_pending_candidates_and_keeps_manual_objects(self):
        state = fixture()
        c = self.candidate(state)
        manual = deepcopy(state['business_objects'][0]);manual['attributes'].append('human_field')
        state['business_objects']=[manual]
        source = fixture()
        runner = StageRunner(QueueClient({'business_objects':source['business_objects']},
            {'use_cases':source['use_cases']},{'candidates':[{**c,'review_status':'Confirmed'}],'observations':['边界待核实']}))
        build_artifacts(state, runner)
        self.assertEqual(state['candidates'][0]['review_status'],'Pending')
        self.assertFalse(any(r['text']==c['text'] for r in state['requirements']))
        self.assertIn('human_field',state['business_objects'][0]['attributes'])
        self.assertIn('human_field',runner.client.requests[1][1]['input']['business_objects'][0]['attributes'])
        self.assertFalse(state['artifacts_stale'])

    def test_candidate_bad_ucs_or_scenario_rejected(self):
        state = fixture();c=self.candidate(state)
        for bad in [{**c,'source_use_case':'unknown'},{**c,'related_test_scenario':'unknown'}]:
            with self.assertRaises(ContractError):
                verify_candidates({'candidates':[bad]},state)

    def test_candidate_confirmation_only_promotes_after_human_action_and_revokes(self):
        state = fixture();c=self.candidate(state);merge_candidates(state,[c])
        count=len(state['requirements'])
        review_candidate(state,c['id'],'Deferred')
        self.assertEqual(len(state['requirements']),count)
        doc=make_document('confirmed-'+c['id']+'.txt',c['text'],document_id='HUMAN-'+c['id'])
        row=deepcopy(state['requirements'][0])
        row.update(text=c['text'],original_text=c['text'],source=[citation(doc,1)],expectations=[])
        promoted=review_candidate(state,c['id'],'Confirmed',structured=row)
        self.assertEqual(len(state['requirements']),count+1)
        self.assertEqual(next(r for r in state['requirements'] if r['id']==promoted)['origin'],'ConfirmedCandidate')
        self.assertTrue(state['artifacts_stale']);self.assertTrue(state['checks_stale'])
        review_candidate(state,c['id'],'Rejected')
        self.assertFalse(any(r['id']==promoted for r in state['requirements']))

    def test_exact_dedup_and_conflict_confirmation_gate(self):
        state=fixture();c=self.candidate(state)
        merge_candidates(state,[c,{**c,'id':'OTHER','text':'预约时长必须大于零！'}])
        self.assertEqual(len(state['candidates']),1)
        state['candidate_relations']=[{'left_id':c['id'],'right_id':'R001','relation':'Conflict'}]
        with self.assertRaisesRegex(ContractError,'acknowledge'):
            review_candidate(state,c['id'],'Confirmed')

    def test_semantic_candidate_conflicts_are_validated(self):
        state=fixture();c=self.candidate(state);merge_candidates(state,[c])
        pair={'left_id':c['id'],'right_id':'R001','relation':'Conflict','reason':'测试对比','evidence':c['evidence']}
        analyze_candidate_relations(state,StageRunner(QueueClient({'pairs':[pair]})))
        self.assertEqual(state['candidate_relations'][0]['relation'],'Conflict')

    def test_dedup_preserves_opposite_numeric_operators(self):
        state=fixture();c=self.candidate(state)
        merge_candidates(state,[{**c,'id':'LESS','text':'capacity < 5'}, {**c,'id':'GREATER','text':'capacity > 5'}])
        self.assertEqual(len(state['candidates']),2)

    def test_cyclic_ucs_dependencies_and_foreign_expectation_evidence_rejected(self):
        state=fixture();u=deepcopy(state['use_cases'][0])
        u['basic_flow'][0]['previous_step']=u['basic_flow'][2]['id']
        with self.assertRaisesRegex(ContractError,'Cyclic'):
            verify_artifacts({'use_cases':[u]},state,'use_cases')
        r=deepcopy(state['requirements'][0]);r['expectations'][0]['evidence']=state['requirements'][1]['source']
        with self.assertRaisesRegex(ContractError,'parent'):
            verify_requirements({'requirements':[r]},state['documents'])

    def test_object_confirmation_preserves_current_ucs_but_content_edit_dirties(self):
        state=fixture();item=deepcopy(state['business_objects'][0]);item['review_status']='Pending'
        state['business_objects']=[item];item=deepcopy(item);item['review_status']='Confirmed'
        edit_object(state,item)
        self.assertFalse(state['artifacts_stale'])
        item['attributes'].append('new_field');edit_object(state,item)
        self.assertTrue(state['artifacts_stale'])

    def test_requirement_and_object_edit_invalidates_and_uses_validated_evidence(self):
        state=fixture();row=deepcopy(state['requirements'][0]);row['action']='ApplyBooking'
        edit_requirement(state,row)
        self.assertEqual(state['requirements'][0]['review_status'],'Pending')
        review_requirement(state,row['id'],'Confirmed')
        item=deepcopy(state['business_objects'][0]);item['name']='Booking'
        edit_object(state,item);self.assertEqual(state['business_objects'][-1]['name'],'Booking')
        edit_object(state,delete_id=item['id']);self.assertEqual(state['business_objects'],[])
        with self.assertRaises(ContractError):review_requirement(state,'unknown','Confirmed')

    def test_invalid_previous_step_and_unconfirmed_reference_rejected(self):
        state=fixture();u=deepcopy(state['use_cases'][0]);u['basic_flow'][1]['previous_step']='missing'
        with self.assertRaises(ContractError):verify_artifacts({'use_cases':[u]},state,'use_cases')
        u=deepcopy(state['use_cases'][0]);u['requirement_ids'].append('UNKNOWN')
        with self.assertRaises(ContractError):verify_artifacts({'use_cases':[u]},state,'use_cases')

    def test_feedback_creates_candidate_without_modifying_baseline(self):
        from consistency_check.workflow import run_checks
        from consistency_check.providers import LexicalEmbedder
        state=fixture('bad');run_checks(state,LexicalEmbedder())
        i=next(i for i in state['issues'] if i['result']=='Missing')
        f=create_feedback(state,i['issue_id']);count=len(state['requirements'])
        same=create_feedback(state,i['issue_id']);self.assertEqual(f,same)
        resolve_feedback(state,f['id'],'RequirementGap','候选业务规则待核实','UCS-RESERVE',state['scenarios'][0]['id'])
        self.assertEqual(len(state['requirements']),count)
        self.assertEqual(state['candidates'][-1]['review_status'],'Pending')
