import json
import os
import unittest
from copy import deepcopy
from unittest.mock import patch

from helpers import ROOT
from consistency_check.contracts import ContractError
from consistency_check.session_config import configure_provider, public_provider
from consistency_check.store import new_state
from consistency_check.vendor.model_client import JSONModelClient, ModelError


class SessionProviderTests(unittest.TestCase):
    def settings(self, embedding=False):
        return {'provider':'siliconflow', 'model':'deepseek-ai/DeepSeek-V4-Flash',
                'api_key':'test-secret-do-not-store', 'embedding':embedding, 'embedding_model':'BAAI/bge-m3'}

    def test_verified_switch_retains_data_and_never_saves_secret(self):
        state = new_state();state['requirements'] = [{'id':'existing'}]
        with patch.dict(os.environ, {'LLM_MODEL':'previous'}, clear=True), patch('consistency_check.session_config.JSONModelClient') as client:
            client.return_value.complete.return_value = {'ok':True};client.return_value.usage = {'total_tokens':5}
            configure_provider(state, self.settings())
            self.assertEqual(os.environ['LLM_MODEL'], 'deepseek-ai/DeepSeek-V4-Flash')
            self.assertEqual(os.environ['LLM_ENDPOINT'], 'https://api.siliconflow.cn/v1/chat/completions')
            self.assertEqual(os.environ[os.environ['LLM_KEY_ENV']], 'test-secret-do-not-store')
            self.assertNotIn('test-secret-do-not-store', json.dumps(state)+json.dumps(public_provider()))
        self.assertEqual(state['requirements'], [{'id':'existing'}])

    def test_chat_failure_keeps_previous_session(self):
        state = new_state()
        with patch.dict(os.environ, {'LLM_MODEL':'previous'}, clear=True), patch('consistency_check.session_config.JSONModelClient') as client:
            before = dict(os.environ)
            client.return_value.complete.side_effect = ModelError('raw private provider body', 'http_error', http_status=401)
            with self.assertRaisesRegex(ContractError, 'HTTP 401'):configure_provider(state, self.settings())
            self.assertEqual(dict(os.environ), before)
        self.assertNotIn('private', json.dumps(state))
        self.assertNotIn('test-secret', json.dumps(state))

    def test_embedding_verified_before_any_configuration_commit(self):
        state = new_state()
        with patch.dict(os.environ, {'LLM_MODEL':'previous'}, clear=True), patch('consistency_check.session_config.JSONModelClient') as client, patch('consistency_check.session_config.RemoteEmbedder') as embedder:
            client.return_value.complete.return_value = {'ok':True};client.return_value.usage = {}
            def embed(_):
                self.assertEqual(os.environ['LLM_MODEL'], 'previous')
                return [[1.,0.]]
            embedder.return_value.embed.side_effect = embed
            configure_provider(state, self.settings(True))
            self.assertEqual(os.environ['EMBEDDING_MODEL'], 'BAAI/bge-m3')
            self.assertEqual(os.environ[os.environ['EMBEDDING_KEY_ENV']], 'test-secret-do-not-store')
            embedder.assert_called_once()

    def test_embedding_failure_does_not_partially_switch_chat(self):
        with patch.dict(os.environ, {'LLM_MODEL':'previous'}, clear=True), patch('consistency_check.session_config.JSONModelClient') as client, patch('consistency_check.session_config.RemoteEmbedder') as embedder:
            before = dict(os.environ)
            client.return_value.complete.return_value = {'ok':True}
            embedder.return_value.embed.side_effect = ContractError('Embedding verification failed')
            with self.assertRaises(ContractError):configure_provider(new_state(), self.settings(True))
            self.assertEqual(dict(os.environ), before)

    def test_invalid_provider_configuration_makes_no_request(self):
        for change in ({'provider':'unknown'}, {'api_key':''}, {'model':''}, {'embedding':'yes'}, {'provider':'deepseek','embedding':True}):
            with self.subTest(change=change), patch('consistency_check.session_config.JSONModelClient') as client:
                with self.assertRaises(ContractError):configure_provider(new_state(), {**self.settings(), **change})
                client.assert_not_called()

    def test_siliconflow_uses_its_own_thinking_parameter(self):
        client = JSONModelClient('https://api.siliconflow.cn/v1/chat/completions','test',key='test-only')
        response = {'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}]}
        with patch.object(client, '_request', return_value=response) as request:
            self.assertEqual(client.complete('Return JSON', {}), {'ok':True})
        self.assertIs(request.call_args.args[0]['enable_thinking'], False)
        self.assertNotIn('thinking', request.call_args.args[0])
