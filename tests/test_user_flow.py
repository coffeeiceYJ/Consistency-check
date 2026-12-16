"""User-flow orchestration tests; provider doubles are never live evidence."""
import json
import unittest
import re
import tempfile
import threading
import time
import urllib.request
from copy import deepcopy
from unittest.mock import patch

from helpers import fixture, QueueClient, ROOT
from consistency_check.contracts import ContractError
from consistency_check.providers import StageRunner
from consistency_check.requirements import make_document
from consistency_check.web import dispatch, make_server
from consistency_check.report import markdown_report
from consistency_check.store import ProjectStore


class UserCheckFlowTests(unittest.TestCase):
    def inputs(self):
        source = fixture()
        original = source['documents'][0]
        document = make_document('user-requirements.md', original['text'])
        rows = json.loads(json.dumps(source['requirements'][:2]).replace(original['id'], document['id']))
        model = {'name': 'user-usecase.puml', 'text': (ROOT/'examples/meeting-room/good/usecase.puml').read_text(encoding='utf-8'),
                 'model_type': 'UseCaseDiagram', 'scope_complete': True}
        return {'documents': [{'name': document['name'], 'text': document['text']}], 'models': [model]}, rows

    def test_new_upload_replaces_old_check_and_never_auto_confirms(self):
        state = fixture('bad');dispatch(state, 'check', {'offline': True})
        old_audit = deepcopy(state['audit']);state['version'] = 8
        data, rows = self.inputs()
        runner = StageRunner(QueueClient({'requirements': rows}))
        with patch('consistency_check.web.configured_runner', return_value=runner):
            dispatch(state, 'prepare_check', data)
        self.assertEqual(state['version'], 8)
        self.assertEqual([m['name'] for m in state['models']], ['user-usecase.puml'])
        self.assertEqual(len(state['requirements']), 2)
        self.assertEqual(state['audit'][:len(old_audit)], old_audit)
        self.assertEqual(state['issues'], [])
        self.assertEqual(state['runs'], [])
        self.assertEqual(state['use_cases'], [])
        self.assertNotIn('closed_vocabulary', state['config'])
        self.assertTrue(all(r['review_status'] == 'Pending' for r in state['requirements']))
        self.assertTrue(all(e['review_status'] == 'Pending' for r in state['requirements'] for e in r['expectations']))
        self.assertEqual(len(runner.client.requests), 1)

    def test_invalid_input_rejected_before_provider_or_mutation(self):
        data, _ = self.inputs()
        variants = [dict(data, models=[]), dict(data, documents=[]), dict(data, reuse_requirements=True),
                    dict(data, models=[{**data['models'][0], 'model_type': 'Unknown'}]),
                    dict(data, models=data['models']*2), dict(data, documents=data['documents']*2),
                    dict(data, models=[{**data['models'][0], 'scope_complete': 'yes'}]),
                    dict(data, documents=[{'name': 'file.pdf', 'text': 'x'}])]
        for invalid in variants:
            with self.subTest(invalid=invalid):
                state = fixture();before = deepcopy(state)
                with patch('consistency_check.web.configured_runner') as provider:
                    with self.assertRaises(ContractError):dispatch(state, 'prepare_check', invalid)
                    provider.assert_not_called()
                self.assertEqual(state, before)

    def test_failed_preparation_keeps_prior_data(self):
        state = fixture();before = deepcopy(state);data, _ = self.inputs()
        with patch('consistency_check.web.configured_runner', side_effect=ContractError('Provider unavailable')):
            with self.assertRaises(ContractError):dispatch(state, 'prepare_check', data)
        self.assertEqual(state, before)

    def test_wrong_diagram_type_or_bad_json_is_rejected_before_extraction(self):
        data,_ = self.inputs()
        state_text = (ROOT/'examples/meeting-room/bad/state.puml').read_text(encoding='utf8')
        for spec in [dict(name='state.puml',text=state_text,model_type='ActivityDiagram'),
                     dict(name='broken.json',text='{',model_type='ActivityDiagram')]:
            with self.subTest(file=spec['name']):
                state = fixture()
                before = deepcopy(state)
                with patch('consistency_check.web.configured_runner') as provider:
                    with self.assertRaises(ContractError):
                        dispatch(state,'prepare_check',{**data,'models':[spec]})
                    provider.assert_not_called()
                self.assertEqual(state,before)

    def test_reusing_reviewed_requirements_does_not_call_llm(self):
        state = fixture();old_requirements = deepcopy(state['requirements']);data, _ = self.inputs()
        with patch('consistency_check.web.configured_runner') as provider:
            dispatch(state, 'prepare_check', {'models': data['models'], 'reuse_requirements': True})
            provider.assert_not_called()
        self.assertEqual(state['requirements'], old_requirements)
        self.assertEqual(len(state['models']), 1)
        self.assertEqual(state['issues'], [])

    def test_human_selection_controls_baseline_and_constraints(self):
        state = fixture();ids = [state['requirements'][0]['id']]
        dispatch(state, 'confirm_requirements', {'ids': ids})
        for requirement in state['requirements']:
            expected = 'Confirmed' if requirement['id'] in ids else 'Deferred'
            self.assertEqual(requirement['review_status'], expected)
            self.assertTrue(all(e['review_status'] == expected for e in requirement['expectations']))
        self.assertTrue(state['checks_stale'])
        for invalid in ([], ['unknown'], ids*2, [None], 'R001'):
            before = deepcopy(state)
            with self.assertRaises(ContractError):dispatch(state, 'confirm_requirements', {'ids': invalid})
            self.assertEqual(state, before)

    def test_local_retrieval_still_uses_live_runner_and_reports_mode(self):
        state = fixture()
        runner = object()
        def completed(working, embedder, actual_runner, affected_only):
            self.assertIs(actual_runner, runner)
            self.assertEqual(embedder.name, 'offline-lexical-vectors')
            working['runs'].append({'mode': 'live'})
        with patch('consistency_check.web.configured_runner', return_value=runner), patch('consistency_check.web.run_checks', side_effect=completed):
            dispatch(state, 'check', {'retrieval_mode': 'lexical'})
        self.assertEqual(state['runs'][-1], {'mode': 'live', 'retrieval_mode': 'lexical'})
        self.assertIn('本地词项候选检索（非语义 Embedding）', markdown_report(state))
        with self.assertRaises(ContractError):dispatch(state, 'check', {'retrieval_mode': 'invented'})

    def test_http_upload_review_check_export_preserves_history(self):
        # This is a contract/HTTP test with a labeled fake extractor and offline
        # checker. It does not claim live LLM quality or human review of real data.
        data, rows = self.inputs()
        with tempfile.TemporaryDirectory() as temp:
            store = ProjectStore(temp);store.save(fixture('bad'))
            server = make_server(store, 0)
            worker = threading.Thread(target=server.serve_forever, daemon=True);worker.start()
            base = f'http://127.0.0.1:{server.server_port}'
            def get(path):return json.load(urllib.request.urlopen(base+path))
            def post(action, payload):
                body = json.dumps({'version': get('/api/state')['version'], 'action': action, 'data': payload}).encode()
                request = urllib.request.Request(base+'/api/action', data=body, headers={'Content-Type': 'application/json', 'X-CSRF-Token': token})
                with urllib.request.urlopen(request) as response:self.assertEqual(response.status, 202)
                for _ in range(200):
                    job = get('/api/job')
                    if job['status'] != 'running':break
                    time.sleep(.01)
                self.assertEqual(job['status'], 'completed', job)
                return job
            try:
                page = urllib.request.urlopen(base+'/').read().decode('utf-8')
                token = re.search(r"const token='([^']+)'", page)[1]
                runner = StageRunner(QueueClient({'requirements': rows}))
                with patch('consistency_check.web.configured_runner', return_value=runner):post('prepare_check', data)
                current = get('/api/state')
                self.assertEqual(len(current['requirements']), 2)
                self.assertEqual(len(current['models']), 1)
                self.assertEqual(current['issues'], [])
                post('confirm_requirements', {'ids': [current['requirements'][0]['id']]})
                current = get('/api/state')
                self.assertEqual([r['review_status'] for r in current['requirements']], ['Confirmed', 'Deferred'])
                post('check', {'offline': True})
                current = get('/api/state')
                self.assertTrue(current['issues'])
                self.assertEqual(current['runs'][-1]['retrieval_mode'], 'lexical')
                job = post('export', {})
                report = urllib.request.urlopen(base+job['reports'][0]).read().decode('utf-8')
                self.assertIn('本地词项候选检索（非语义 Embedding）', report)
                self.assertEqual(len(store.load_version(1)['models']), 5)
            finally:
                server.shutdown();server.server_close();worker.join()
