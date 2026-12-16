import unittest
from copy import deepcopy

from helpers import fixture, obligation_decision, QueueClient
from consistency_check.checks import issue
from consistency_check.findings import summarize_results
from consistency_check.model_scope import apply_business_scope
from consistency_check.obligation_checks import check_obligations, positive_structure_check
from consistency_check.obligations import build_obligations, project_obligations
from consistency_check.providers import LexicalEmbedder, StageRunner
from consistency_check.workflow import run_checks


class ScopeFindingsTests(unittest.TestCase):
    def obligation(self, ident, kind, text, trigger='', evidence=()):
        return dict(id=ident, requirement_id='R', kind=kind, text=text, actor='',
                    trigger=trigger, condition='', expectation=None, business_objects=[],
                    evidence=list(evidence), dependency_ids=[])

    def test_scope_uses_per_file_evidence_and_keeps_missing_outcome_in_scope(self):
        state=fixture('bad')
        model=next(m for m in state['models'] if m['model_type']=='SequenceDiagram')
        state['models']=[model]
        refs=state['requirements'][0]['source']
        obligations=[
            self.obligation('Q','action','browse rooms',evidence=refs),
            self.obligation('R','postcondition','release slot','rejected',refs),
            self.obligation('B','business_object','time slot',evidence=refs)]
        projections=project_obligations(obligations,['SequenceDiagram'])

        class Client:
            def complete(self, _prompt, request):
                data=request['input']
                outcome=next(t for t in data['tasks'] if t['kind']=='postcondition')
                assert outcome['scope_basis']=='trigger' and 'text' not in outcome and 'source' not in outcome
                elements={e['kind']:e for e in data['model']['elements']}
                anchor=elements['operand']['id']
                return {'profile':dict(summary='Reservation',actors=[],business_objects=[],
                                       boundaries=[],anchor_ids=[anchor]),
                        'decisions':[dict(projection_id=t['projection_id'],anchor_ids=[anchor],
                                          scope='Outside' if t.get('text')=='browse rooms' else 'Required',
                                          reason='Approval scenario')
                                     for t in data['tasks']]}
        apply_business_scope(state,projections,{o['id']:o for o in obligations},{},
                             {'SequenceDiagram'},StageRunner(Client(), retries=0))
        by_obligation={p['obligation_id']:p for p in projections}
        self.assertEqual(by_obligation['Q']['applicability'],'Not Applicable')
        self.assertEqual(by_obligation['B']['applicability'],'Not Applicable')
        outcome=by_obligation['R']
        self.assertEqual(outcome['applicability'],'Applicable')
        anchor=outcome['model_scopes'][0]['anchor_ids'][0]
        self.assertTrue(any(e['id']==anchor and e['kind']=='operand' for e in model['elements']))
        self.assertEqual(outcome['model_scopes'][0]['evidence'][0]['document_id'],model['id'])

    def test_empty_rejection_branch_is_still_in_scope(self):
        state = fixture('bad')
        claims = [m for m in state['models'] if m['model_type'] in ('SequenceDiagram','ActivityDiagram')]
        state['models'] = claims
        obligation = self.obligation('RELEASE','postcondition','时段恢复', '申请被拒绝后',
                                     state['requirements'][0]['source'])
        types = {m['model_type'] for m in claims}
        projections = project_obligations([obligation],types)
        class OutsideClient:
            def complete(self, _prompt, request):
                model = request['input']['model']
                anchor = model['elements'][0]['id']
                return {'profile': dict(summary='审批',anchor_ids=[anchor],actors=[],business_objects=[],boundaries=[]),
                        'decisions':[dict(projection_id='P01',scope='Outside',reason='分支内无释放动作',anchor_ids=[anchor])]}
        apply_business_scope(state,projections,{obligation['id']:obligation},{},types,StageRunner(OutsideClient()))
        self.assertTrue(all(p['model_scopes'][0]['scope']=='Required' for p in projections))

    def test_branch_guard_can_trigger_a_release_without_a_separate_message(self):
        obligation=self.obligation('O','postcondition','release slot','rejected')
        state=fixture('good')
        for model_type,trigger_kind in [('SequenceDiagram','operand'),('ActivityDiagram','control_flow')]:
            model=next(m for m in state['models'] if m['model_type']==model_type)
            projection=project_obligations([obligation],[model_type])[0]
            trigger=next(e for e in model['elements'] if e['kind']==trigger_kind
                         and e['properties'].get('guard')=='rejected')
            release=next(e for e in model['elements'] if e['name']=='ReleaseRejectedSlot')
            self.assertTrue(positive_structure_check(obligation,projection,[model],[release['id']],[trigger['id']])[0])

    def test_a_known_approver_anchors_scope_when_the_use_case_itself_is_missing(self):
        state=fixture('bad')
        model=next(m for m in state['models'] if m['model_type']=='UseCaseDiagram')
        state['models']=[model]
        claim=self.obligation('A','capability','Department approves request',evidence=state['requirements'][0]['source'])
        projection=project_obligations([claim],['UseCaseDiagram'])[0]

        class Client:
            def complete(self, _prompt, request):
                source=request['input']
                approver=next(e['id'] for e in source['model']['elements'] if e['name']=='DepartmentApprover')
                return {'profile':dict(summary='Reservation functions',actors=[],business_objects=[],
                                       boundaries=[],anchor_ids=[approver]),
                        'decisions':[dict(projection_id=source['tasks'][0]['projection_id'],
                                          anchor_ids=[approver],scope='Outside',reason='Use case is absent')]}

        apply_business_scope(state,[projection],{'A':claim},{},
                             {'UseCaseDiagram'},StageRunner(Client(), retries=0))
        self.assertEqual(projection['applicability'],'Applicable')
        self.assertEqual(projection['model_scopes'][0]['scope'],'Required')

    def test_duplicate_trigger_repairs_merge_only_in_the_same_file(self):
        state=fixture('bad')
        req=state['requirements'][0]
        model=next(m for m in state['models'] if m['model_type']=='StateMachineDiagram')
        obligations=[self.obligation('A','postcondition','release slot','rejected'),
                     self.obligation('B','postcondition','notify user','rejected')]
        state['obligations']=obligations
        rows=[]
        for model_id, ident in [(model['id'],'A'),(model['id'],'B'),('other-file','A')]:
            row=issue(req,model['model_type'],'Lifecycle','Missing','Trigger not reachable',
                      model_id=model_id,expectation_id=ident)
            row.update(obligation_id=ident,failure_part='trigger')
            rows.append(row)
        rows.append(issue(None,model['model_type'],'Reverse Traceability','Uncertain','No reviewed link',
                          [model['elements'][0]],model_id=model['id']))
        state['issues']=rows
        before=deepcopy(rows)
        summary=summarize_results(state)
        self.assertEqual(summary['counts'],dict(defect=2,review=0,coverage=1,verified=0))
        self.assertIn([rows[0]['issue_id'],rows[1]['issue_id']], [i['record_ids'] for i in summary['items']])
        self.assertEqual(state['issues'],before)

    def test_cancellation_entry_is_separate_from_release_and_reports_one_root(self):
        for variant, complete, false_missing, expected in (
            ('bad', True, False, 1),
            ('good', True, False, 0),
            ('bad', False, False, 0),
            ('good', True, True, 0),
        ):
            with self.subTest(variant=variant, complete=complete, false_missing=false_missing):
                state = fixture(variant)
                model = next(m for m in state['models'] if m['model_type']=='StateMachineDiagram')
                model['scope_complete'] = complete
                requirement = next(r for r in state['requirements'] if r['id']=='R008')
                # Use the claims from the interactive run. Its extracted
                # expectation describes the release edge, not the entry edge.
                release_exp = next(e for e in requirement['expectations'] if e['rule']=='transition')
                release_exp.update(id='RELEASE', subject={'kind':'state', 'name':'已取消'},
                                   target={'kind':'state', 'name':'空闲'}, value='取消后释放')
                requirement.update(action='取消预约', preconditions=['会议尚未开始'],
                                   postconditions=['时间段重新开放'], expectations=[release_exp])
                state.update(models=[model], requirements=[requirement], issues=[])
                obligations = build_obligations(state)
                projections = project_obligations(obligations, ['StateMachineDiagram'])
                by_id = {o['id']: o for o in obligations}
                state['obligation_applicabilities'] = projections

                class Client:
                    def complete(self, _prompt, request):
                        data = request['input']
                        tasks = data['tasks']
                        if 'model' in data:
                            anchor = next(e['id'] for e in data['model']['elements'] if e['name']=='ReleaseCancelledSlot')
                            test.assertEqual({t['kind'] for t in tasks}, {'action', 'precondition', 'postcondition'})
                            return {'profile': dict(summary='预约状态机', actors=[], business_objects=[],
                                                    boundaries=[], anchor_ids=[anchor]),
                                    'decisions': [dict(projection_id=t['projection_id'], scope='Covered',
                                                       expectation_id='RELEASE', reason='已有规则覆盖', anchor_ids=[anchor])
                                                  for t in tasks]}
                        decisions = []
                        for task in tasks:
                            claim = task['obligation']
                            kind = claim['kind']
                            elements = {e['name']: e['id'] for e in task['elements']}
                            ident = task['projection_id']
                            release = elements['ReleaseCancelledSlot']
                            entry = elements.get('CancelReservation')
                            if kind == 'state_transition':
                                decision = obligation_decision(ident, 'Consistent', '释放转换存在，与需求一致', witnesses=[release])
                            elif kind == 'postcondition':
                                if entry and not false_missing or not task['exhaustive_inventory']:
                                    decision = obligation_decision(ident, 'Consistent', '执行取消后释放', witnesses=[release],
                                                                   trigger_element_ids=[entry] if entry and not false_missing else [])
                                else:
                                    if not false_missing:
                                        test.assertIn({'state_id': elements['Cancelled'],
                                                       'outgoing_transition_ids': [release]},
                                                      task['unreachable_state_entries'])
                                    decision = obligation_decision(ident, 'Missing', '缺少进入已取消的转换', witnesses=[release],
                                                                   subject_element_ids=[elements['Cancelled']], failure_part='trigger')
                            elif entry:
                                decision = obligation_decision(ident, 'Consistent', '取消转换可达且带守卫', witnesses=[entry],
                                                               trigger_element_ids=[entry] if kind=='precondition' else [])
                            elif kind == 'precondition':
                                test.assertEqual(claim['trigger'], '取消预约')
                                decision = obligation_decision(ident, 'Uncertain', '取消动作缺失，无法核查守卫', witnesses=[release])
                            else:
                                decision = obligation_decision(ident, 'Missing', '缺少取消动作', failure_part='trigger')
                            decisions.append(decision)
                        return {'decisions': decisions}

                test = self
                runner = StageRunner(Client(), retries=0)
                apply_business_scope(state, projections, by_id, {}, {'StateMachineDiagram'}, runner)
                self.assertTrue(all(p['applicability']=='Applicable' for p in projections
                                    if by_id[p['obligation_id']]['kind'] in ('action', 'precondition', 'postcondition')))
                # Seed retrieval with the release edge and its adjacent lifecycle path.
                state['obligation_mappings'] = [
                    dict(projection_id=p['id'], obligation_id=p['obligation_id'],
                         candidate_element_id=e['id'], model_type='StateMachineDiagram',
                         is_related=True, review_status='Pending')
                    for p in projections if p['applicability']=='Applicable' for e in model['elements']]
                state['issues'], errors = check_obligations(state, runner, ['StateMachineDiagram'])
                self.assertEqual(errors, [])
                summary = summarize_results(state)
                self.assertEqual(summary['counts']['defect'], expected)
                if expected:
                    defect = next(i for i in summary['items'] if i['channel']=='defect')
                    self.assertEqual(len(defect['record_ids']), 4)
                    self.assertIn('Cancelled', defect['reasoning'])
                    self.assertIn('会议尚未开始', defect['suggestion'])
                    self.assertEqual(summary['counts']['review'], 0)
                elif variant == 'good' and not false_missing:
                    self.assertEqual(summary['counts']['verified'], 4)
                else:
                    outcome = next(i for i in state['issues'] if i['obligation_kind']=='postcondition')
                    self.assertEqual(outcome['result'], 'Uncertain')
                    self.assertNotIn('与需求一致', outcome['reasoning'])

    def test_offline_examples_group_dependent_checks_by_the_missing_element(self):
        for case, expected_count in [('good',0),('bad',9)]:
            with self.subTest(case=case):
                state=fixture(case)
                run_checks(state,LexicalEmbedder())
                summary=summarize_results(state)
                self.assertEqual(summary['counts']['defect'],expected_count)
                if case=='bad':
                    records={row['issue_id']:row['expectation_id'] for row in state['issues']}
                    grouped=[{records[ident] for ident in row['record_ids']} for row in summary['items']]
                    self.assertIn({'SEQ-FINAL-CHECK','SEQ-FINAL-ORDER','SEQ-ATOMIC'},grouped)

    def test_omitted_atomicity_cannot_be_reported_as_a_missing_activity_outcome(self):
        state=fixture('good')
        requirement=state['requirements'][0]
        model=next(m for m in state['models'] if m['model_type']=='ActivityDiagram')
        state['models']=[model]
        claim=self.obligation('WRITE','postcondition','create record','confirm',requirement['source'])
        claim['requirement_id']=requirement['id']
        projection=project_obligations([claim],['ActivityDiagram'])[0]
        state.update(obligations=[claim],obligation_applicabilities=[projection])

        class Client:
            def complete(self, _prompt, request):
                task=request['input']['tasks'][0]
                return {'decisions':[obligation_decision(task['projection_id'], 'Missing',
                    'No atomic combined fragment', failure_part='atomicity')]}

        issues,errors=check_obligations(state,StageRunner(Client(),retries=0),['ActivityDiagram'])
        self.assertEqual(errors,[])
        self.assertEqual(issues[0]['result'],'Uncertain')
        self.assertEqual(issues[0]['report_channel'],'coverage')

    def test_activity_static_constraint_is_optional_and_absence_is_not_a_defect(self):
        state = fixture('bad')
        model = next(m for m in state['models'] if m['model_type']=='ActivityDiagram')
        state['models'] = [model]
        requirement = state['requirements'][-1]
        claim = self.obligation('STATE_LIST','constraint','list of permitted states',evidence=requirement['source'])
        claim['requirement_id'] = requirement['id']
        projection = project_obligations([claim], ['ActivityDiagram'])[0]
        scope_client = QueueClient({'profile':dict(summary='Approval',anchor_ids=['E001'],
            actors=[],business_objects=[],boundaries=[]),
            'decisions':[dict(projection_id='P01',scope='Required',anchor_ids=['E001'],reason='Approval')]})
        apply_business_scope(state,[projection],{claim['id']:claim},{},
                             {'ActivityDiagram'},StageRunner(scope_client))
        self.assertEqual(projection['model_scopes'][0]['scope'],'Optional')
        state.update(obligations=[claim], obligation_applicabilities=[projection])
        client = QueueClient({'decisions':[obligation_decision(projection['id'],'Missing','No state node')]})
        issues, errors = check_obligations(state,StageRunner(client),['ActivityDiagram'])
        state['issues'] = issues
        self.assertEqual(errors, [])
        self.assertEqual(issues[0]['result'],'Not Applicable')
        self.assertEqual(summarize_results(state)['counts']['defect'],0)

    def test_semantic_ambiguity_and_missing_contradiction_stay_unconfirmed(self):
        for verdict, assessment, equivalent, expected in [
            ('Missing','Ambiguous',False,'Uncertain'),
            ('Missing','AbsentInInventory',True,'Uncertain'),
            ('Conflict','Ambiguous',False,'Uncertain'),
            ('Conflict','AbsentInInventory',False,'Uncertain'),
            ('Conflict','ExplicitContradiction',False,'Conflict'),
        ]:
            with self.subTest(verdict=verdict, assessment=assessment, equivalent=equivalent):
                state = fixture('bad')
                model = next(m for m in state['models'] if m['model_type']=='ActivityDiagram')
                state['models'] = [model]
                requirement = state['requirements'][5]
                claim = self.obligation('HOLD','action','hold room',evidence=requirement['source'])
                claim['requirement_id'] = requirement['id']
                projection = project_obligations([claim], ['ActivityDiagram'])[0]
                action = next(e for e in model['elements'] if e['name']=='WriteReservation')
                state.update(obligations=[claim], obligation_applicabilities=[projection],
                    obligation_mappings=[dict(projection_id=projection['id'],obligation_id=claim['id'],
                        candidate_element_id=action['id'],is_related=True,review_status='Pending')])
                answer = {'decisions':[obligation_decision(projection['id'],verdict,'Check write semantics',
                    witnesses=[action['id']],evidence_assessment=assessment,
                    possible_equivalent_element_ids=[action['id']] if equivalent else [])]}
                issues, errors = check_obligations(state,StageRunner(QueueClient(answer,answer)),['ActivityDiagram'])
                self.assertEqual(errors, [])
                self.assertEqual(issues[0]['result'],expected)
