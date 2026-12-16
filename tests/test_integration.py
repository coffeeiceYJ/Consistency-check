import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch

from helpers import fixture, ROOT
from consistency_check.contracts import ContractError
from consistency_check.cli import main
from consistency_check.store import ProjectStore
from consistency_check.providers import LexicalEmbedder
from consistency_check.workflow import run_checks
from consistency_check.report import export_report
from consistency_check.metrics import classification_metrics, top_k_recall, hallucination_rate
from consistency_check.web import make_server


class IntegrationTests(unittest.TestCase):
    def test_provider_configuration_recovers_after_service_restart(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=False):
            store=ProjectStore(temp)
            state=fixture()
            store.save(state)
            old_server=make_server(store,0)
            old_port=old_server.server_port
            def start(server):
                worker=threading.Thread(target=server.serve_forever,daemon=True)
                worker.start()
                self.addCleanup(worker.join,2)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
            start(old_server)
            with urllib.request.urlopen(f'http://127.0.0.1:{old_port}/api/session') as response:
                old_token=json.load(response)['token']
            # A job may also have committed while the old browser tab was open.
            store.save(state)
            server=make_server(store,0)
            start(server)
            base=f'http://127.0.0.1:{server.server_port}'
            secret='test-only-provider-credential'
            data=json.dumps({'action':'configure_provider','version':1,'data':{
                'provider':'siliconflow','api_key':secret,'model':'deepseek-ai/DeepSeek-V4-Flash',
                'embedding':False,'embedding_model':''
            }}).encode()
            def submit(token, origin):
                return urllib.request.urlopen(urllib.request.Request(base+'/api/action',data,
                    {'Content-Type':'application/json','X-CSRF-Token':token,'Origin':origin}))
            with patch('consistency_check.session_config.JSONModelClient') as provider:
                provider.return_value.complete.return_value={'ok':True}
                provider.return_value.usage={}
                with self.assertRaises(urllib.error.HTTPError) as stale:
                    submit(old_token,base)
                self.assertEqual(stale.exception.code,403)
                self.assertEqual(json.load(stale.exception)['code'],'stale_session')
                with urllib.request.urlopen(base+'/api/session') as response:
                    self.assertEqual(response.headers['Cache-Control'],'no-store')
                    new_token=json.load(response)['token']
                self.assertNotEqual(old_token,new_token)
                origin='http://example.invalid'
                with self.assertRaises(urllib.error.HTTPError) as foreign:
                    urllib.request.urlopen(urllib.request.Request(base+'/api/session',headers={'Origin':origin}))
                self.assertEqual(foreign.exception.code,403)
                with self.assertRaises(urllib.error.HTTPError) as foreign:
                    submit(new_token,origin)
                self.assertEqual(foreign.exception.code,403)
                provider.assert_not_called()
                with submit(new_token,base) as receipt:
                    self.assertEqual(receipt.status,202)
                import time
                for _ in range(100):
                    job=json.load(urllib.request.urlopen(base+'/api/job'))
                    if job['status']!='running':break
                    time.sleep(.02)
                self.assertEqual(job['status'],'completed',job)
                provider.return_value.complete.assert_called_once()
                self.assertNotIn(secret,json.dumps(store.load()))
                self.assertEqual(store.load()['requirements'],state['requirements'])

    def test_json_csv_html_markdown_export_and_no_overwrite(self):
        state=fixture('bad');run_checks(state,LexicalEmbedder())
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp)/'report';export_report(state,out)
            self.assertEqual({p.name for p in out.iterdir()},{'report.md','report.html','result.json','checks.csv','audit.jsonl'})
            data=json.loads((out/'result.json').read_text(encoding='utf-8'))
            self.assertEqual(len(data['issues']),len(state['issues']))
            self.assertIn('原文证据',(out/'report.md').read_text(encoding='utf-8'))
            with self.assertRaises(ContractError):export_report(state,out)

    def test_cli_offline_init_check_review_recheck_export(self):
        with tempfile.TemporaryDirectory() as temp:
            project=str(Path(temp)/'project')
            self.assertEqual(main(['init',project,'--manifest',str(ROOT/'examples/meeting-room/bad/case.json'),'--offline']),0)
            self.assertEqual(main(['check',project,'--offline','--output',str(Path(temp)/'export')]),0)
            self.assertEqual(main(['review',project,'requirement','R001','Rejected']),0)
            self.assertEqual(main(['check',project,'--offline','--affected-only']),0)
            state=ProjectStore(project).load()
            self.assertEqual(state['version'],4)
            self.assertTrue(state['artifacts_stale'])
            self.assertFalse([i for i in state['issues'] if i['requirement_id']=='R001'])

    def test_demo_module_entrypoint(self):
        with tempfile.TemporaryDirectory() as temp:
            env={**os.environ,'PYTHONPATH':str(ROOT/'src'),'PYTHONUTF8':'1'}
            result=subprocess.run([sys.executable,'-m','consistency_check','demo','--case','bad','--output',str(Path(temp)/'report')],cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('offline-deterministic',result.stdout)

    def test_http_state_csrf_async_action_and_export(self):
        with tempfile.TemporaryDirectory() as temp:
            store=ProjectStore(temp);store.save(fixture())
            server=make_server(store,0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            try:
                page=urllib.request.urlopen(base+'/').read().decode()
                self.assertIn('需求与 UML 一致性检查',page)
                token=re.search(r"const token='([^']+)'",page)[1]
                state=json.load(urllib.request.urlopen(base+'/api/state'))
                body=json.dumps({'version':state['version'],'action':'check','data':{'offline':True}}).encode()
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(urllib.request.Request(base+'/api/action',data=body,headers={'Content-Type':'application/json'}))
                self.assertEqual(caught.exception.code,403)
                request=urllib.request.Request(base+'/api/action',data=body,headers={'Content-Type':'application/json','X-CSRF-Token':token})
                self.assertEqual(urllib.request.urlopen(request).status,202)
                import time
                for _ in range(100):
                    job=json.load(urllib.request.urlopen(base+'/api/job'))
                    if job['status']!='running':break
                    time.sleep(.02)
                self.assertEqual(job['status'],'completed',job)
                self.assertTrue(store.load()['issues'])
                body=json.dumps({'version':store.load()['version'],'action':'export'}).encode()
                request=urllib.request.Request(base+'/api/action',data=body,headers={'X-CSRF-Token':token})
                urllib.request.urlopen(request).close()
                for _ in range(100):
                    job=json.load(urllib.request.urlopen(base+'/api/job'))
                    if job['status']!='running':break
                    time.sleep(.02)
                self.assertEqual(job['status'],'completed',job)
                report=urllib.request.urlopen(base+job['reports'][0]).read().decode()
                self.assertIn('一致性检查报告',report)
            finally:
                server.shutdown();server.server_close();thread.join()

    def test_metrics_have_explicit_counts(self):
        metrics=classification_metrics({'a','x'},{'a','b'},{'a','b','x','z'})
        self.assertEqual((metrics['tp'],metrics['fp'],metrics['fn'],metrics['tn']),(1,1,1,1))
        self.assertEqual(metrics['f1'],.5)
        self.assertEqual(top_k_recall([{'requirement_id':'R','candidates':[{'element_id':'E'}]}],{('R','E'),('R','F')}),.5)
        self.assertEqual(hallucination_rate([{'id':'C1'},{'id':'C2'}],{'C2'}),.5)

    def test_failed_embedding_keeps_prior_results_and_marks_stale(self):
        state=fixture();run_checks(state,LexicalEmbedder());prior=json.dumps(state['issues'],sort_keys=True)
        class Broken:
            name='broken-test-double'
            def embed(self,_):raise ContractError('deliberate embedding failure')
        with self.assertRaises(ContractError):run_checks(state,Broken())
        self.assertEqual(json.dumps(state['issues'],sort_keys=True),prior)
        self.assertTrue(state['checks_stale'])
        self.assertEqual(state['audit'][-1]['event'],'pipeline_failed')
