import json
import os
import re
import tempfile
import threading
import time
import unittest
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from helpers import ROOT
from consistency_check.contracts import ContractError
from consistency_check.store import ProjectStore, new_state
from consistency_check.web import capabilities, dispatch, make_server


class IdParser(HTMLParser):
    def __init__(self):
        super().__init__();self.ids=[]

    def handle_starttag(self, tag, attrs):
        self.ids.extend(v for k,v in attrs if k=='id')


class VisualWorkbenchTests(unittest.TestCase):
    def test_dom_ids_unique_and_script_targets_present(self):
        folder=ROOT/'src/consistency_check/static'
        markup=(folder/'index.html').read_text(encoding='utf-8')
        parser=IdParser();parser.feed(markup)
        self.assertEqual(len(parser.ids),len(set(parser.ids)), 'duplicate IDs can miswire section clicks')
        for name in ('app.js','visuals.js','user-flow.js','obligations.js'):
            code=(folder/name).read_text(encoding='utf-8')
            targets=re.findall(r"\$\('([^']+)'\)",code)
            self.assertFalse(set(targets)-set(parser.ids), name)
            self.assertNotIn('.innerHTML',code)
        app=(folder/'app.js').read_text(encoding='utf-8')
        self.assertNotIn("$('artifacts').onclick",app)
        self.assertIn("$('generateArtifacts').onclick",app)

    def test_capabilities_return_no_credential_values(self):
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'private-llm-value','EMBEDDING_API_KEY':'private-vector-value',
                                   'EMBEDDING_ENDPOINT':'https://example.invalid/embeddings','EMBEDDING_MODEL':'test',
                                   'LLM_KEY_ENV':'DEEPSEEK_API_KEY','EMBEDDING_KEY_ENV':'EMBEDDING_API_KEY'}):
            data=capabilities()
        self.assertTrue(data['live_configured'])
        self.assertTrue(all(type(v) is bool for v in data.values()))
        self.assertNotIn('private',json.dumps(data))

    def test_demo_switch_and_history_restore_create_new_versions(self):
        with tempfile.TemporaryDirectory() as temp:
            store=ProjectStore(temp);state=new_state('My original project');store.save(state)
            dispatch(state,'load_demo',{'case':'bad'},store);store.save(state)
            self.assertEqual(state['demo_case'],'bad')
            self.assertEqual(len(state['models']),5)
            self.assertTrue(any(i['result']=='Missing' for i in state['issues']))
            dispatch(state,'load_demo',{'case':'good'},store);store.save(state)
            self.assertFalse(any(i['result'] in ('Missing','Conflict') for i in state['issues']))
            dispatch(state,'restore_version',{'version':1},store);store.save(state)
            self.assertEqual(state['name'],'My original project')
            self.assertEqual(state['requirements'],[])
            self.assertEqual(state['version'],4)
            self.assertEqual(store.versions(),[1,2,3,4])
            self.assertEqual(store.load_version(2)['demo_case'],'bad')
            with self.assertRaises(ContractError):store.load_version('../CURRENT')
            with self.assertRaises(ContractError):dispatch(state,'load_demo',{'case':'../../private'},store)

    def test_http_visual_assets_and_one_click_example_action(self):
        with tempfile.TemporaryDirectory() as temp:
            store=ProjectStore(temp);store.save(new_state())
            server=make_server(store,0);worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            base=f'http://127.0.0.1:{server.server_port}'
            try:
                page=urllib.request.urlopen(base+'/').read().decode('utf-8')
                token=re.search(r"const token='([^']+)'",page)[1]
                assets = re.findall(r'(?:src|href)="(/static/[^"]+)"', page)
                self.assertIn('/static/obligations.js', assets)
                for asset in assets:
                    mime = 'text/css' if asset.endswith('.css') else 'text/javascript'
                    with urllib.request.urlopen(base+asset) as response:
                        self.assertIn(mime,response.headers['Content-Type']);self.assertTrue(response.read())
                available=json.load(urllib.request.urlopen(base+'/api/capabilities'));self.assertTrue(available['offline_available'])
                history=json.load(urllib.request.urlopen(base+'/api/history'));self.assertEqual(history,{'versions':[1]})
                body=json.dumps({'version':1,'action':'load_demo','data':{'case':'bad'}}).encode()
                request=urllib.request.Request(base+'/api/action',data=body,headers={'X-CSRF-Token':token,'Content-Type':'application/json'})
                with urllib.request.urlopen(request) as response:self.assertEqual(response.status,202)
                for _ in range(100):
                    job=json.load(urllib.request.urlopen(base+'/api/job'))
                    if job['status']!='running':break
                    time.sleep(.02)
                self.assertEqual(job['status'],'completed',job)
                self.assertEqual(store.load()['version'],2)
                self.assertEqual(store.load()['demo_case'],'bad')
            finally:
                server.shutdown();server.server_close();worker.join()
