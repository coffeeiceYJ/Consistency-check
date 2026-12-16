import unittest
from copy import deepcopy

from helpers import fixture, obligation_decision, QueueClient
from consistency_check.obligations import build_obligations, project_obligations
from consistency_check.obligation_checks import positive_structure_check, aggregate_obligations, check_obligations
from consistency_check.providers import StageRunner, LexicalEmbedder
from consistency_check.structural_mapping import map_obligations


class ObligationCheckTests(unittest.TestCase):
    def test_bad_evidence_only_retries_its_own_obligation(self):
        state = fixture('bad')
        model = next(m for m in state['models'] if m['model_type']=='ClassDiagram')
        state['models'] = [model]
        build_obligations(state)
        obligations = [o for o in state['obligations'] if o['kind']=='multiplicity' and o['expectation']]
        first, second = project_obligations(obligations,['ClassDiagram'])
        association = next(e for e in model['elements'] if e['kind']=='association')
        projections = [first,second]
        state.update(obligations=obligations,obligation_applicabilities=projections,
            obligation_mappings=[dict(projection_id=p['id'],obligation_id=p['obligation_id'],
                candidate_element_id=association['id'],is_related=True,review_status='Pending') for p in projections])
        class Client:
            def __init__(self):
                self.batches = []
            def complete(self, _prompt, request):
                tasks = request['input']['tasks']
                self.batches.append([task['projection_id'] for task in tasks])
                decisions = []
                for task in tasks:
                    ident = task['projection_id']
                    alias = next(e['id'] for e in task['elements'] if e['kind']=='association')
                    witness = 'UNKNOWN' if ident==second['id'] and len(tasks)==2 else alias
                    decisions.append(obligation_decision(ident,'Consistent','Test',witnesses=[witness]))
                return {'decisions':decisions}
        client = Client()
        issues,errors = check_obligations(state,StageRunner(client),['ClassDiagram'])
        self.assertEqual(errors,[])
        self.assertEqual(client.batches,[[first['id'],second['id']],[second['id']]])
        self.assertEqual({row['result'] for row in issues},{'Conflict','Consistent'})

    def obligation(self,kind='postcondition'):
        return {'id':'O','requirement_id':'R','kind':kind,'text':'release slot','trigger':'CancelReservation',
                'condition':'','actor':'User','business_objects':['Reservation'],'expectation':None,'dependency_ids':[],'evidence':[]}

    def test_cancellation_action_alone_cannot_satisfy_release_postcondition(self):
        s=fixture('bad');m=next(m for m in s['models'] if m['model_type']=='ActivityDiagram')
        cancel=next(e['id'] for e in m['elements'] if e['name']=='CancelReservation')
        p=project_obligations([self.obligation()],['ActivityDiagram'])[0]
        ok,reason=positive_structure_check(self.obligation(),p,[m],[cancel],[cancel])
        self.assertFalse(ok);self.assertTrue(reason)

    def test_unreachable_cancelled_fragment_cannot_prove_lifecycle_outcome(self):
        s=fixture('bad');m=next(m for m in s['models'] if m['model_type']=='StateMachineDiagram')
        release=next(e['id'] for e in m['elements'] if e['name']=='ReleaseCancelledSlot')
        available=next(e['id'] for e in m['elements'] if e['name']=='Available')
        p=project_obligations([self.obligation()],['StateMachineDiagram'])[0]
        ok,_=positive_structure_check(self.obligation(),p,[m],[available],[release])
        self.assertFalse(ok)

    def test_parallel_transition_to_same_state_does_not_prove_release(self):
        def element(ident, kind, **properties):
            return {'id':ident, 'kind':kind, 'properties':properties}
        model={'id':'M','elements':[
            element('init','initial'),element('approved','state'),element('cancelled','state'),
            element('free','state'),element('start','transition',source='init',target='approved'),
            element('cancel','transition',source='approved',target='cancelled'),
            element('release','transition',source='cancelled',target='free'),
        ]}
        obligation=self.obligation()
        projection=project_obligations([obligation],['StateMachineDiagram'])[0]
        def accepts():
            return positive_structure_check(obligation,projection,[model],['release'],['cancel'])[0]
        self.assertTrue(accepts())
        model['elements'].append(element('bypass','transition',source='cancelled',target='free'))
        self.assertFalse(accepts())
        model['elements'].remove(model['elements'][-1])
        next(e for e in model['elements'] if e['id']=='cancel')['properties']['target']='free'
        model['elements'].append(element('unrelated','transition',source='approved',target='cancelled'))
        self.assertFalse(accepts())

    def test_state_nodes_cannot_prove_an_action_or_class_attribute(self):
        s=fixture();m=next(m for m in s['models'] if m['model_type']=='StateMachineDiagram')
        available=next(e['id'] for e in m['elements'] if e['name']=='Available')
        o=self.obligation('action');p=project_obligations([o],['StateMachineDiagram'])[0]
        self.assertFalse(positive_structure_check(o,p,[m],[available],[])[0])

    def test_valid_cancellation_release_paths_pass_in_activity_and_state_models(self):
        s=fixture('good');o=self.obligation()
        for mt in ('ActivityDiagram','StateMachineDiagram'):
            with self.subTest(mt=mt):
                m=next(m for m in s['models'] if m['model_type']==mt)
                trigger=next(e['id'] for e in m['elements'] if e['name']=='CancelReservation')
                outcome=next(e['id'] for e in m['elements'] if e['name']=='ReleaseCancelledSlot')
                p=project_obligations([o],[mt])[0]
                self.assertTrue(positive_structure_check(o,p,[m],[outcome],[trigger])[0])

    def test_bypass_around_release_and_attribute_on_wrong_owner_are_rejected(self):
        s=fixture('good');m=next(m for m in s['models'] if m['model_type']=='ActivityDiagram')
        trigger=next(e['id'] for e in m['elements'] if e['name']=='CancelReservation')
        outcome=next(e['id'] for e in m['elements'] if e['name']=='ReleaseCancelledSlot')
        final=next(e['id'] for e in m['elements'] if e['kind']=='final')
        m['elements'].append({'id':'BYPASS','kind':'control_flow','name':'bypass',
            'properties':{'source':trigger,'target':final},'evidence':[]})
        p=project_obligations([self.obligation()],['ActivityDiagram'])[0]
        self.assertFalse(positive_structure_check(self.obligation(),p,[m],[outcome],[trigger])[0])
        m=next(m for m in s['models'] if m['model_type']=='ClassDiagram')
        attribute=next(e for e in m['elements'] if e['kind']=='attribute')
        o=self.obligation('attribute');o['expectation']={'model_type':'ClassDiagram','subject':{'name':'WrongOwner'}}
        p=project_obligations([o],['ClassDiagram'])[0]
        self.assertFalse(positive_structure_check(o,p,[m],[attribute['id']],[])[0])

    def test_order_or_outcome_cannot_join_elements_from_separate_models(self):
        s=fixture();m=next(m for m in s['models'] if m['model_type']=='ActivityDiagram')
        second=deepcopy(m);second['id']='SECOND'
        for e in second['elements']:e['id']='SECOND-'+e['id']
        o=self.obligation();p=project_obligations([o],['ActivityDiagram'])[0]
        first=next(e['id'] for e in m['elements'] if e['kind']=='action')
        other=next(e['id'] for e in second['elements'] if e['kind']=='action')
        self.assertFalse(positive_structure_check(o,p,[m,second],[other],[first])[0])

    def test_requirement_summary_needs_every_applicable_obligation(self):
        s=fixture();s['models']=s['models'][:1]
        s['obligation_applicabilities']=[{'id':str(i),'obligation_id':str(i),'requirement_id':'R',
            'model_type':'UseCaseDiagram','applicability':'Applicable'} for i in range(2)]
        s['obligation_results']=[{'projection_id':'0','result':'Consistent'},{'projection_id':'1','result':'Uncertain'}]
        rows=aggregate_obligations(s,['UseCaseDiagram'])
        self.assertEqual(rows[0]['result'],'Uncertain');self.assertEqual(rows[0]['satisfied'],1)

    def test_false_consistency_is_limited_and_missing_requires_exhaustive_second_stage(self):
        s=fixture('bad');s['requirements']=s['requirements'][:1]
        s['models']=[next(m for m in s['models'] if m['model_type']=='ActivityDiagram')]
        build_obligations(s);s['config']['threshold']=-1;map_obligations(s,LexicalEmbedder())
        o=next(o for o in s['obligations'] if not o['expectation'] and o['kind']=='action')
        s['obligations']=[o];s['obligation_applicabilities']=project_obligations([o],['ActivityDiagram'])
        class Client:
            def __init__(self):self.requests=[]
            def complete(self,system,request):
                data=request['input'];self.requests.append(data)
                return {'decisions':[obligation_decision(t['projection_id'], 'Missing', 'not represented')
                    for t in data['tasks']]}
        client=Client();issues,errors=check_obligations(s,StageRunner(client,retries=0),['ActivityDiagram'])
        self.assertEqual(errors,[]);self.assertEqual(issues[0]['result'],'Missing')
        self.assertEqual(len(client.requests),2)
        self.assertFalse(client.requests[0]['tasks'][0]['exhaustive_inventory'])
        self.assertTrue(client.requests[1]['tasks'][0]['exhaustive_inventory'])
        self.assertEqual(issues[0]['evidence'],o['evidence'])

    def test_optional_review_exhaustion_retains_the_first_pass(self):
        s=fixture('bad');s['requirements']=s['requirements'][:1]
        s['models']=[next(m for m in s['models'] if m['model_type']=='ActivityDiagram')]
        build_obligations(s)
        o=next(o for o in s['obligations'] if not o['expectation'] and o['kind']=='action')
        s['obligations']=[o]
        s['obligation_applicabilities']=project_obligations([o],['ActivityDiagram'])
        class Client:
            def complete(self, system, request):
                return {'decisions':[obligation_decision(t['projection_id'], 'Uncertain',
                    'insufficient evidence', confidence=.5) for t in request['input']['tasks']]}
        runner=StageRunner(Client(),max_calls=1)
        issues,errors=check_obligations(s,runner,['ActivityDiagram'])
        self.assertEqual(errors,[])
        self.assertEqual(runner.calls,1)
        self.assertEqual(issues[0]['result'],'Uncertain')
        self.assertEqual(issues[0]['evidence'],o['evidence'])
        self.assertIn('insufficient evidence',issues[0]['reasoning'])
        self.assertEqual(issues[0]['review_deferred'],'exhaustive_call_budget')

    def test_optional_review_cap_preserves_remaining_run_budget(self):
        s=fixture('bad');s['requirements']=s['requirements'][:1]
        build_obligations(s)
        o=next(o for o in s['obligations'] if not o['expectation'] and o['kind']=='action')
        types=['UseCaseDiagram','ActivityDiagram']
        s['obligations']=[o]
        s['obligation_applicabilities']=project_obligations([o],types)
        class Client:
            def complete(self, system, request):
                return {'decisions':[obligation_decision(t['projection_id'],
                    'Missing' if t['exhaustive_inventory'] else 'Uncertain', 'needs checking')
                    for t in request['input']['tasks']]}
        runner=StageRunner(Client(),max_calls=5)
        issues,errors=check_obligations(s,runner,types)
        self.assertEqual(errors,[])
        self.assertEqual(runner.calls,3)
        self.assertEqual({i['result'] for i in issues},{'Missing','Uncertain'})
        self.assertEqual(sum('review_deferred' in i for i in issues),1)

    def test_model_evidence_is_bound_to_the_selected_witness(self):
        s=fixture('good');s['requirements']=s['requirements'][:1]
        model=next(m for m in s['models'] if m['model_type']=='UseCaseDiagram')
        s['models']=[model]
        build_obligations(s)
        o=next(o for o in s['obligations'] if not o['expectation'] and o['kind']=='action')
        s['obligations']=[o]
        s['obligation_applicabilities']=project_obligations([o],['UseCaseDiagram'])
        projection=s['obligation_applicabilities'][0]
        element=next(e for e in model['elements'] if e['name']=='ApplyReservation')
        s['obligation_mappings']=[{'projection_id':projection['id'],'obligation_id':o['id'],
            'candidate_element_id':element['id'],'is_related':True,'review_status':'Pending'}]
        class Client:
            def complete(self, system, request):
                return {'decisions':[obligation_decision(projection['id'], 'Consistent',
                    'the operation has an explicit use case', witnesses=[element['id']])]}
        issues,errors=check_obligations(s,StageRunner(Client()),['UseCaseDiagram'])
        self.assertEqual(errors,[])
        self.assertEqual(issues[0]['result'],'Consistent')
        self.assertEqual(issues[0]['evidence'],o['evidence']+element['evidence'])

    def test_partial_model_cannot_be_missing_from_top_k_absence(self):
        s=fixture('bad');s['requirements']=s['requirements'][:1]
        s['models']=[next(m for m in s['models'] if m['model_type']=='ActivityDiagram')];s['models'][0]['scope_complete']=False
        build_obligations(s);map_obligations(s,LexicalEmbedder())
        o=next(o for o in s['obligations'] if not o['expectation'] and o['kind']=='action')
        s['obligations']=[o];s['obligation_applicabilities']=project_obligations([o],['ActivityDiagram'])
        class Client:
            def complete(self,system,request):
                return {'decisions':[obligation_decision(t['projection_id'], 'Missing', 'absent locally')
                    for t in request['input']['tasks']]}
        runner=StageRunner(Client(),retries=0);issues,errors=check_obligations(s,runner,['ActivityDiagram'])
        self.assertEqual(issues[0]['result'],'Uncertain');self.assertEqual(runner.calls,1)

    def test_contradictory_multiplicity_verdict_is_retried(self):
        for failure_fields in (
            {'failure_part': 'structure', 'suggestion': 'Set the room end to 1'},
            {'failure_part': 'structure'},
            {'suggestion': 'Set the room end to 1'},
            {'difference': 'Different', 'violates_requirement': 'Yes'},
        ):
            for corrected in (True, False):
                with self.subTest(failure_fields=failure_fields, corrected=corrected):
                    state = fixture('bad')
                    model = next(m for m in state['models'] if m['model_type'] == 'ClassDiagram')
                    state['models'] = [model]
                    build_obligations(state)
                    obligation = next(o for o in state['obligations'] if o['kind'] == 'multiplicity'
                        and o['expectation'] and o['expectation']['value'] == '1')
                    projection = project_obligations([obligation], ['ClassDiagram'])[0]
                    association = next(e for e in model['elements'] if e['kind'] == 'association')
                    state.update(obligations=[obligation], obligation_applicabilities=[projection],
                        obligation_mappings=[{'projection_id': projection['id'], 'obligation_id': obligation['id'],
                            'candidate_element_id': association['id'], 'is_related': True, 'review_status': 'Pending'}])
                    def answer(result, **fields):
                        return {'decisions': [obligation_decision(projection['id'], result,
                            'The model allows multiple rooms per reservation.', witnesses=[association['id']], **fields)]}
                    bad = answer('Consistent', **failure_fields)
                    client = QueueClient(bad, answer('Conflict', failure_part='structure',
                        suggestion='Set the room end to 1') if corrected else bad)
                    runner = StageRunner(client, retries=1)
                    issues, errors = check_obligations(state, runner, ['ClassDiagram'])
                    self.assertEqual(runner.calls, 2)
                    self.assertIn('Consistent', client.requests[1][1]['repair'])
                    self.assertEqual(issues[0]['result'], 'Conflict' if corrected else 'Uncertain')
                    self.assertEqual(bool(errors), not corrected)
                    if corrected:
                        for ref in obligation['evidence'] + association['evidence']:
                            self.assertIn(ref, issues[0]['evidence'])

    def test_bilingual_class_bindings_verify_attribute_owner_and_target_multiplicity(self):
        for variant, kind, condition, expected in (
            ('good', 'attribute', 'normal', 'Consistent'),
            ('good', 'attribute', 'values_as_type', 'Uncertain'),
            ('good', 'attribute', 'wrong_owner', 'Uncertain'),
            ('good', 'attribute', 'ambiguous', 'Uncertain'),
            ('good', 'multiplicity', 'reverse', 'Consistent'),
            ('bad', 'multiplicity', 'normal', 'Conflict'),
        ):
            with self.subTest(variant=variant, kind=kind, condition=condition):
                state = fixture(variant)
                model = next(m for m in state['models'] if m['model_type']=='ClassDiagram')
                state['models'] = [model]
                build_obligations(state)
                obligation = next(o for o in state['obligations'] if o['kind']==kind and o['expectation']
                                  and (kind=='attribute' or o['expectation']['value']=='1'))
                elements = {e['name']:e for e in model['elements']}
                reservation, room = elements['Reservation']['id'], elements['MeetingRoom']['id']
                obligation['expectation']['subject']['name'] = '预约'
                obligation['expectation']['target']['name'] = '状态' if kind=='attribute' else '会议室'
                witness = (elements['status'] if kind=='attribute'
                           else next(e for e in model['elements'] if e['kind']=='association'))
                if condition=='wrong_owner':
                    witness['properties']['owner'] = room
                if condition=='values_as_type':
                    obligation['expectation']['value'] = '待审批|已批准'
                if condition=='reverse':
                    props = witness['properties']
                    props['source'], props['target'] = props['target'], props['source']
                    props['ends'].reverse()
                projection = project_obligations([obligation], ['ClassDiagram'])[0]
                state.update(obligations=[obligation], obligation_applicabilities=[projection],
                    obligation_mappings=[{'projection_id': projection['id'], 'obligation_id': obligation['id'],
                        'candidate_element_id': e['id'], 'is_related': True, 'review_status': 'Pending'}
                        for e in (witness,elements['Reservation'],elements['MeetingRoom'])])
                decision = obligation_decision(projection['id'], 'Consistent', 'claims it matches',
                    witnesses=[witness['id']],
                    subject_element_ids=[reservation,room] if condition=='ambiguous' else [reservation],
                    target_element_ids=[witness['id'] if kind=='attribute' else room])
                client = QueueClient({'decisions':[decision]}, {'decisions':[decision]})
                issues, errors = check_obligations(state, StageRunner(client), ['ClassDiagram'])
                self.assertEqual(errors, [])
                self.assertEqual(issues[0]['result'], expected)
                if condition=='values_as_type':
                    self.assertIn('属性归属已验证',issues[0]['reasoning'])
                if expected=='Conflict':
                    self.assertIn('MeetingRoom 端', issues[0]['suggestion'])
