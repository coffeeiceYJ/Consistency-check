import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from helpers import fixture, QueueClient
from consistency_check.contracts import (ContractError, validate, SEMANTIC, verify_sources,
    obj, TEXT, NUMBER, BOOL)
from consistency_check.providers import StageRunner, validate_vectors, RemoteEmbedder
from consistency_check.store import new_state, ProjectStore, invalidate
from consistency_check.vendor.model_client import JSONModelClient, ModelError


class ContractTests(unittest.TestCase):
    def test_strict_types_extra_fields_and_nonfinite(self):
        schema = obj(text=TEXT, confidence=NUMBER, flag=BOOL)
        valid = dict(text='literal', confidence=.5, flag=True)
        validate(schema, valid)
        for bad in [{**valid, 'confidence': float('nan')}, {**valid, 'confidence': True},
                    {**valid, 'flag': 1}, {**valid, 'other': 2}, {**valid, 'text': ' '}]:
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                validate(schema, bad)
        with self.assertRaises(ContractError):
            validate({'type':'string','pattern':'x'}, 'y')

    def test_literal_evidence_line_and_document_scope(self):
        state = fixture()
        ref = state['requirements'][0]['source'][0]
        verify_sources([ref], state['documents'])
        for bad in [{**ref, 'quote':'invented'}, {**ref,'start_line':99}, {**ref,'document_id':'missing'}]:
            with self.assertRaises(ContractError):
                verify_sources([bad], state['documents'])
        with self.assertRaises(ContractError):
            verify_sources([ref], state['documents'], {'MODEL-1'})

    def test_schema_failure_retries_and_audits(self):
        client = QueueClient({}, {'text':'valid'})
        audit = []
        runner = StageRunner(client, retries=1, audit=audit)
        result = runner.run('requirements', {}, obj(text=TEXT))
        self.assertEqual(result, {'text':'valid'})
        self.assertEqual([x['status'] for x in audit], ['failed','completed'])
        self.assertIn('repair', client.requests[1][1])
        self.assertEqual(runner.calls, 2)

    def test_semantic_validator_retries_and_exhaustion(self):
        runner = StageRunner(QueueClient({'text':'wrong'}, {'text':'wrong'}), retries=1)
        def reject(_):
            raise ContractError('wrong anchor')
        with self.assertRaisesRegex(ContractError, 'failed after 2'):
            runner.run('requirements', {}, obj(text=TEXT), reject)
        runner = StageRunner(QueueClient({'text':'ok'}), max_calls=1)
        runner.run('requirements', {}, obj(text=TEXT))
        with self.assertRaisesRegex(ModelError, 'budget'):
            runner.run('requirements', {}, obj(text=TEXT))

    def test_provider_transport_retries_are_bounded(self):
        runner = StageRunner(QueueClient(ModelError('transport'), {'text':'ok'}), retries=1)
        with patch('consistency_check.providers.time.sleep'):
            self.assertEqual(runner.run('requirements', {}, obj(text=TEXT)), {'text':'ok'})
        self.assertEqual(runner.calls,2)

    def test_permanent_http_errors_fail_fast_with_safe_diagnostics(self):
        for status in (400, 401, 402, 403, 404, 413, 422):
            client = QueueClient(ModelError('secret request body must never appear', 'http_error', http_status=status), {'text':'unused'})
            runner = StageRunner(client)
            with patch('consistency_check.providers.time.sleep') as delay:
                with self.assertRaisesRegex(ContractError, f'failed after 1 attempts: HTTP {status}') as raised:
                    runner.run('applicability', {}, obj(text=TEXT))
                delay.assert_not_called()
            self.assertEqual(runner.calls, 1)
            self.assertEqual(runner.audit[0]['http_status'], status)
            self.assertEqual(runner.audit[0]['failure_kind'], 'http_error')
            self.assertNotIn('secret', str(raised.exception)+json.dumps(runner.audit))
            if status == 402:self.assertIn('余额不足', str(raised.exception))

    def test_rate_limit_is_retryable_and_records_actual_attempts(self):
        client = QueueClient(ModelError('untrusted provider text', 'http_error', http_status=429), {'text':'ok'})
        runner = StageRunner(client)
        with patch('consistency_check.providers.time.sleep'):
            self.assertEqual(runner.run('requirements', {}, obj(text=TEXT)), {'text':'ok'})
        self.assertEqual(runner.calls, 2)
        self.assertEqual(runner.audit[0]['http_status'], 429)

    def test_truncation_and_timeout_are_distinguished_without_raw_responses(self):
        for kind, expected in [('timeout','超时'), ('truncated_output','长度上限')]:
            runner = StageRunner(QueueClient(ModelError('private response', kind)), retries=0)
            with self.assertRaisesRegex(ContractError, expected):runner.run('requirements', {}, obj(text=TEXT))
            self.assertEqual(runner.audit[0]['failure_kind'], kind)
            self.assertNotIn('private', json.dumps(runner.audit))

    def test_truncation_is_not_retried_with_unchanged_output_budget(self):
        client=QueueClient(ModelError('private response','truncated_output',finish_reason='length'), {'text':'unused'})
        runner=StageRunner(client)
        with self.assertRaisesRegex(ContractError,'failed after 1 attempts') as error:
            runner.run('applicability',{},obj(text=TEXT))
        self.assertEqual(len(client.requests),1)
        self.assertEqual(error.exception.diagnostic['failure_kind'],'truncated_output')

    def test_progress_contains_stage_counts_without_request_content(self):
        runner=StageRunner(QueueClient({'text':'ok'}));events=[];runner.on_progress=events.append
        runner.run('requirements',{'private':'must not appear'},obj(text=TEXT))
        self.assertEqual([e['status'] for e in events],['running','completed'])
        self.assertEqual(events[-1]['calls'],1)
        self.assertNotIn('private',json.dumps(events))

    def test_validated_cache_avoids_api_call_and_never_includes_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            first=QueueClient({'text':'ok'});first.provenance={'model':'test-model','api_key':'private-credential'}
            StageRunner(first,cache_directory=temp).run('requirements',{'id':'one'},obj(text=TEXT))
            second=QueueClient();second.provenance={'model':'test-model','api_key':'a-different-private-credential'}
            runner=StageRunner(second,cache_directory=temp)
            self.assertEqual(runner.run('requirements',{'id':'one'},obj(text=TEXT)),{'text':'ok'})
            self.assertEqual(runner.calls,0);self.assertTrue(runner.audit[-1]['cached'])
            self.assertNotIn('credential',''.join(p.name+p.read_text(encoding='utf-8') for p in Path(temp).iterdir()))

    def test_cached_output_is_revalidated_by_current_evidence_verifier(self):
        with tempfile.TemporaryDirectory() as temp:
            StageRunner(QueueClient({'text':'old'}),cache_directory=temp).run('requirements',{},obj(text=TEXT))
            client=QueueClient({'text':'new'});runner=StageRunner(client,cache_directory=temp)
            def verify(data):
                if data['text']=='old':raise ContractError('changed source verification')
            self.assertEqual(runner.run('requirements',{},obj(text=TEXT),verify),{'text':'new'})
            self.assertEqual(runner.calls,1)

    def test_cache_is_invalidated_by_model_input_and_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            StageRunner(QueueClient({'text':'old'}),cache_directory=temp).run('requirements',{'id':1},obj(text=TEXT))
            for change in ('input','model','corrupt'):
                client=QueueClient({'text':change});payload={'id':1}
                if change=='input':payload={'id':2}
                elif change=='model':client.provenance={'model':'different'}
                else:
                    for file in Path(temp).glob('*.json'):file.write_text('broken JSON',encoding='utf-8')
                runner=StageRunner(client,cache_directory=temp)
                self.assertEqual(runner.run('requirements',payload,obj(text=TEXT)),{'text':change})
                self.assertEqual(runner.calls,1)

    def test_json_client_rejects_truncation_and_nonobjects(self):
        client = JSONModelClient('https://example.invalid/chat/completions', 'test', key='test-secret')
        for response in [dict(choices=[dict(finish_reason='length', message={'content':'{}'})]),
                         dict(choices=[dict(finish_reason='stop', message={'content':'[]'})]),
                         dict(choices=[dict(finish_reason='stop', message={'content':'not JSON'})])]:
            with patch.object(client, '_request', return_value=response), self.assertRaises(ModelError):
                client.complete('test', {})
        self.assertNotIn('test-secret', json.dumps(client.provenance))
        with self.assertRaises(ValueError):
            JSONModelClient('http://unsafe.invalid', 'test', key='test')

    def test_embedding_dimensions_zero_and_nonfinite(self):
        for vecs in [[], [[]], [[0,0]], [[float('inf')]], [[True]], [[1],[1,2]]]:
            with self.subTest(vecs=vecs), self.assertRaises(ContractError):
                validate_vectors(vecs, 2 if len(vecs)==2 else 1)

    def test_remote_embeddings_restore_index_order(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*_): pass
            def read(self,_):
                return json.dumps({'data':[{'index':1,'embedding':[0,1]},{'index':0,'embedding':[1,0]}]}).encode()
        with patch.dict(os.environ, {'UNIT_EMBED_KEY':'test-only'}):
            embedder = RemoteEmbedder('https://example.invalid/embeddings','test','UNIT_EMBED_KEY')
        with patch('urllib.request.urlopen', return_value=Response()):
            self.assertEqual(embedder.embed(['a','b']), [[1,0],[0,1]])


class StoreTests(unittest.TestCase):
    def test_atomic_history_and_optimistic_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            store = ProjectStore(temp)
            state = new_state()
            store.save(state)
            stale = deepcopy(state)
            state['name']='edited'
            store.save(state)
            self.assertEqual(store.load()['name'], 'edited')
            old = json.loads((Path(temp)/'history'/'000001.json').read_text())
            self.assertEqual(old['name'], 'ConsistencyCheck')
            with self.assertRaisesRegex(ContractError, 'changed'):
                store.save(stale)
            self.assertFalse((Path(temp)/'.write.lock').exists())

    def test_invalidation_clears_only_affected_model_type(self):
        state = fixture()
        state['issues']=[{'model_type':'UseCaseDiagram'},{'model_type':'ClassDiagram'}]
        state['dirty_model_types']=[]
        invalidate(state, ['UseCaseDiagram'])
        self.assertEqual(state['issues'],[{'model_type':'ClassDiagram'}])
        self.assertEqual(state['dirty_model_types'],['UseCaseDiagram'])
        self.assertTrue(state['checks_stale'])
