import json
import unittest
from copy import deepcopy

from helpers import fixture, ROOT, QueueClient
from consistency_check.contracts import ContractError, citation
from consistency_check.providers import LexicalEmbedder, StageRunner
from consistency_check.workflow import run_checks
from consistency_check.checks import (check_project, SequenceChecker, ActivityChecker,
    StateMachineChecker, UseCaseChecker, ClassChecker)
from consistency_check.mapping import map_requirements, review_applicability
from consistency_check.requirements import make_document, review_requirement
from consistency_check.uml import import_model


class CheckerTests(unittest.TestCase):
    def test_semantic_absence_without_confirmed_scope_remains_uncertain_without_retry(self):
        state=fixture();r=state['requirements'][0];model=next(m for m in state['models'] if m['model_type']=='ClassDiagram')
        exp={'id':'SCOPE-TEST','rule':'presence','model_type':'ClassDiagram','subject':{'kind':'class','name':'Reservation'},
             'target':{'kind':'','name':''},'value':'','context':'','evidence':r['source'],'review_status':'Confirmed'}
        response={'result':'Missing','reasoning':'proposed absence','evidence_ids':['E001'],'confidence':.95}
        runner=StageRunner(QueueClient(response));checker=ClassChecker(state,runner)
        checker.semantic(r,exp,model['elements'])
        self.assertEqual(runner.calls,1);self.assertEqual(checker.errors,[])
        self.assertEqual(checker.output[0]['result'],'Uncertain')
        self.assertIn('判定前提',checker.output[0]['reasoning'])
        self.assertTrue(any(a['event']=='semantic_verdict_limited' for a in state['audit']))

    def test_semantic_uncertainty_does_not_accept_invented_citations(self):
        state=fixture();r=state['requirements'][0];model=next(m for m in state['models'] if m['model_type']=='ClassDiagram')
        exp={'id':'CITATION-TEST','rule':'presence','model_type':'ClassDiagram','subject':{'kind':'class','name':'Reservation'},
             'target':{'kind':'','name':''},'value':'','context':'','evidence':r['source'],'review_status':'Confirmed'}
        response={'result':'Missing','reasoning':'proposed absence','evidence_ids':['invented'],'confidence':.95}
        checker=ClassChecker(state,StageRunner(QueueClient(response),retries=0))
        checker.semantic(r,exp,model['elements'])
        self.assertEqual(len(checker.errors),1)
        self.assertEqual(checker.output[0]['result'],'Uncertain')
    def test_semantic_catalog_binds_original_model_and_requirement_evidence(self):
        state=fixture();r=state['requirements'][0]
        model=next(m for m in state['models'] if m['model_type']=='ClassDiagram')
        exp=deepcopy(r['expectations'][0]);exp['evidence']=r['source']
        class CatalogClient:
            def complete(self,system,request):
                self.payload=request['input']
                refs=self.payload['evidence_catalog']
                return {'result':'Consistent','reasoning':'explicit local evidence',
                    'evidence_ids':[refs[0]['id'],next(a['id'] for a in refs if a['document_id']==model['id'])], 'confidence':.9}
        client=CatalogClient();checker=ClassChecker(state,StageRunner(client,retries=0))
        checker.semantic(r,exp,model['elements'])
        self.assertEqual(checker.errors,[])
        self.assertEqual(checker.output[0]['result'],'Consistent')
        refs=checker.output[0]['evidence']
        self.assertEqual(refs[0],r['source'][0])
        self.assertIn(refs[1],[a for e in model['elements'] for a in e['evidence']])
        self.assertNotIn('expectations',client.payload['requirement'])

    def test_semantic_catalog_rejects_duplicate_ids_and_unrelated_mapping_context(self):
        state=fixture();r=state['requirements'][0]
        model=next(m for m in state['models'] if m['model_type']=='ClassDiagram')
        exp=deepcopy(r['expectations'][0]);exp['evidence']=r['source']
        state['mappings']=[{'requirement_id':r['id'],'model_type':'ClassDiagram','candidate_element_id':'OUTSIDE',
                            'evidence':[{'quote':'not in current context'}]}]
        client=QueueClient({'result':'Uncertain','reasoning':'duplicate', 'evidence_ids':['E001','E001'],'confidence':.3})
        checker=ClassChecker(state,StageRunner(client,retries=0))
        checker.semantic(r,exp,model['elements'])
        self.assertEqual(len(checker.errors),1)
        self.assertEqual(client.requests[0][1]['input']['mappings'],[])
    def test_llm_selector_kind_case_matches_parser_kinds_without_broadening(self):
        state=fixture();checker=ClassChecker(state)
        expected=checker.select({'kind':'class','name':'Reservation'})
        self.assertTrue(expected)
        self.assertEqual(checker.select({'kind':'Class','name':'Reservation'}),expected)
        self.assertEqual(checker.select({'kind':' CLASS ','name':'Reservation'}),expected)
        self.assertEqual(checker.select({'kind':'Actor','name':'Reservation'}),[])

    def test_all_nine_planted_defects_and_original_evidence(self):
        state=fixture('bad');run_checks(state,LexicalEmbedder())
        labels=json.loads((ROOT/'examples/meeting-room/expected-labels.json').read_text())['planted_defects']
        found={i['expectation_id'] for i in state['issues'] if i['result'] in ('Missing','Conflict')}
        self.assertTrue(set(labels)<=found,set(labels)-found)
        for ident in labels:
            issue=next(i for i in state['issues'] if i['expectation_id']==ident)
            self.assertTrue(issue['requirement_id'])
            self.assertTrue(issue['evidence'])
            self.assertIn('review_status',issue)
        # A preliminary availability check must not satisfy the final check.
        final=next(i for i in state['issues'] if i['expectation_id']=='SEQ-FINAL-CHECK')
        self.assertEqual(final['result'],'Missing')

    def test_correct_models_have_no_missing_or_conflict(self):
        state=fixture();run_checks(state,LexicalEmbedder())
        self.assertFalse([i for i in state['issues'] if i['result'] in ('Missing','Conflict')])
        self.assertTrue([i for i in state['issues'] if i['result']=='Consistent'])

    def test_only_confirmed_business_object_attributes_are_checked(self):
        state=fixture('bad');map_requirements(state,LexicalEmbedder())
        results=ClassChecker(state).run()
        self.assertTrue(any(i['expectation_id'] and i['expectation_id'].startswith('OBJ-ATTR-') and i['result']=='Missing' for i in results))
        state['business_objects'][0]['review_status']='Pending'
        results=ClassChecker(state).run()
        self.assertFalse(any(i['expectation_id'] and i['expectation_id'].startswith('OBJ-ATTR-') for i in results))

    def test_absence_defaults_uncertain_without_closed_vocabulary(self):
        state=fixture('bad');state['config']['closed_vocabulary']=False
        run_checks(state,LexicalEmbedder())
        self.assertFalse([i for i in state['issues'] if i['result']=='Missing'])
        uc=next(i for i in state['issues'] if i['expectation_id']=='UC-5')
        self.assertEqual(uc['result'],'Uncertain')

    def test_partial_syntax_or_scope_blocks_missing(self):
        for partial in ('syntax','scope'):
            state=fixture('bad')
            for model in state['models']:
                if partial=='syntax':
                    model['complete']=False;model['diagnostics']=[{'line':1,'message':'unsupported test syntax'}]
                else:model['scope_complete']=False
            run_checks(state,LexicalEmbedder())
            self.assertFalse([i for i in state['issues'] if i['result']=='Missing'])

    def test_not_applicable_and_unconfirmed_requirements_are_not_missing(self):
        state=fixture('bad');map_requirements(state,LexicalEmbedder())
        review_applicability(state,'R005','UseCaseDiagram','Not Applicable')
        issues=UseCaseChecker(state).run()
        self.assertFalse([i for i in issues if i['expectation_id']=='UC-5'])
        review_requirement(state,'R005','Rejected')
        issues=UseCaseChecker(state).run()
        self.assertFalse([i for i in issues if i['requirement_id']=='R005'])

    def sequence_case(self,source):
        state=fixture();state['models']=[]
        import_model(state,make_document('seq.puml',source,'model','SEQ'),'SequenceDiagram',True)
        state['requirements']=[state['requirements'][8]]
        state['requirements'][0]['expectations']=[e for e in state['requirements'][0]['expectations'] if e['id']=='SEQ-FINAL-ORDER']
        map_requirements(state,LexicalEmbedder())
        return state

    def test_sequence_wrong_order_is_conflict(self):
        state=self.sequence_case('@startuml\nSystem -> Store : WriteReservation\nSystem -> Store : FinalAvailabilityCheck\n@enduml')
        i=next(i for i in SequenceChecker(state).run() if i['expectation_id']=='SEQ-FINAL-ORDER')
        self.assertEqual(i['result'],'Conflict')

    def test_optional_or_alternative_predecessor_is_not_guaranteed(self):
        for fragment in ('alt available','opt available','loop attempts'):
            state=self.sequence_case('@startuml\n'+fragment+'\nSystem -> Store : FinalAvailabilityCheck\nend\nSystem -> Store : WriteReservation\n@enduml')
            i=next(i for i in SequenceChecker(state).run() if i['expectation_id']=='SEQ-FINAL-ORDER')
            self.assertEqual(i['result'],'Uncertain')

    def test_activity_bypass_does_not_prove_mandatory_order(self):
        state=fixture();state['models']=[]
        source='@startuml\nstart\nif (check) then (yes)\n:FinalAvailabilityCheck;\nelse (no)\n:Skip;\nendif\n:WriteReservation;\nstop\n@enduml'
        import_model(state,make_document('activity.puml',source,'model','A'),'ActivityDiagram',True)
        state['requirements']=[state['requirements'][8]]
        exp=deepcopy(state['requirements'][0]['expectations'][1]);exp.update(model_type='ActivityDiagram',id='A-ORDER')
        exp['subject']['kind']='action';exp['target']['kind']='action'
        state['requirements'][0]['expectations']=[exp]
        state['artifacts_stale']=True
        map_requirements(state,LexicalEmbedder())
        i=next(i for i in ActivityChecker(state).run() if i['expectation_id']=='A-ORDER')
        self.assertEqual(i['result'],'Uncertain')

    def test_activity_never_runs_state_consistency_rule(self):
        state=fixture();run_checks(state,LexicalEmbedder())
        self.assertFalse([i for i in state['issues'] if i['model_type']=='ActivityDiagram' and 'State Consistency' in i['check_rule']])

    def test_state_action_order_uses_transition_graph(self):
        state=fixture();state['models']=[];state['requirements']=[state['requirements'][8]]
        exp=deepcopy(state['requirements'][0]['expectations'][1]);exp.update(model_type='StateMachineDiagram',id='T-ORDER')
        exp['subject']['kind']='transition';exp['target']['kind']='transition'
        state['requirements'][0]['expectations']=[exp];state['artifacts_stale']=True
        source='@startuml\n[*] --> Available\nAvailable --> Written : WriteReservation\nWritten --> Checked : FinalAvailabilityCheck\n@enduml'
        import_model(state,make_document('states.puml',source,'model','STATES'),'StateMachineDiagram',True)
        map_requirements(state,LexicalEmbedder())
        row=next(i for i in StateMachineChecker(state).run() if i['expectation_id']=='T-ORDER')
        self.assertEqual(row['result'],'Conflict')

    def test_reverse_traceability_is_uncertain_until_exhaustively_reviewed(self):
        state=fixture();model=state['models'][0]
        doc=next(d for d in state['documents'] if d['id']==model['id'])
        doc['text']=doc['text'].replace('@enduml','usecase SellData\n@enduml')
        import_model(state,doc,'UseCaseDiagram',True)
        map_requirements(state,LexicalEmbedder())
        extra=next(e for e in state['models'][-1]['elements'] if e['name']=='SellData')
        i=next(i for i in UseCaseChecker(state).run() if extra['id'] in i['model_element_ids'])
        self.assertEqual(i['result'],'Uncertain')
        state['config']['baseline_complete']=True
        # A complete human review of every baseline requirement, not Top-K absence.
        state['mappings'] += [{'requirement_id':r['id'],'model_type':'UseCaseDiagram','model_id':model['id'],
                              'candidate_element_id':extra['id'],'is_related':False,'review_status':'Confirmed'} for r in state['requirements']]
        i=next(i for i in UseCaseChecker(state).run() if extra['id'] in i['model_element_ids'])
        self.assertEqual(i['result'],'Unsupported')

    def test_structurally_invalid_usecase_relationship_is_program_verified(self):
        state=fixture();state['models']=[]
        import_model(state,make_document('uc.puml','@startuml\nactor User\nusecase Book\nUser .> Book : <<include>>\n@enduml','model','U'),'UseCaseDiagram',True)
        result=UseCaseChecker(state).run()
        self.assertTrue(any(i['result']=='Conflict' and i['check_rule']=='U4 Relationship End Types' for i in result))

    def test_semantic_provider_failure_preserves_uncertain_and_partial(self):
        state=fixture('bad');state['config']['closed_vocabulary']=False
        map_requirements(state,LexicalEmbedder())
        runner=StageRunner(QueueClient(*[{}]*100),retries=0,max_calls=100)
        check_project(state,runner,['UseCaseDiagram'])
        self.assertEqual(state['runs'][-1]['status'],'partial')
        self.assertTrue(any(i['result']=='Uncertain' for i in state['issues']))

    def test_partial_recheck_reuses_current_mapping_without_embedding_again(self):
        state=fixture('bad');run_checks(state,LexicalEmbedder())
        state['runs'][-1]['status']='partial'
        state['runs'][-1]['failures']=[{'stage':'semantic_check','expectation_id':'retry'}]
        before=deepcopy(state['mappings']);run_count=len(state['runs'])
        class NoRetrieval:
            def embed(self,texts):
                raise AssertionError('Current mappings should be reused')
        run_checks(state,NoRetrieval(),affected_only=True)
        self.assertEqual(state['mappings'],before)
        self.assertEqual(len(state['runs']),run_count+1)
        self.assertEqual(state['runs'][-1]['status'],'completed')

    def test_requirement_update_and_model_replacement_recheck_affected_type(self):
        state=fixture('bad');run_checks(state,LexicalEmbedder())
        before={i['issue_id'] for i in state['issues'] if i['model_type']=='ClassDiagram'}
        good=fixture();doc=next(d for d in good['documents'] if d['id']=='MODEL-1')
        import_model(state,doc,'UseCaseDiagram',True)
        run_checks(state,LexicalEmbedder(),affected_only=True)
        self.assertEqual(before,{i['issue_id'] for i in state['issues'] if i['model_type']=='ClassDiagram'})
        self.assertFalse([i for i in state['issues'] if i['model_type']=='UseCaseDiagram' and i['result']=='Missing'])
