"""Run a real LiSSA-backed offline demo and verify expected results, without credentials."""
from datetime import datetime
import json
from pathlib import Path
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from reqcheck import load_request, check
from reqcheck.retrieval import LiSSARetriever
from reqcheck.reporting import write_report

out=ROOT/'outputs'/('demo-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
summary=[]
for name,expected in [('wrong-order','存在冲突'),('correct-order','一致'),('unsupported',None)]:
    request=load_request(ROOT/'test-cases'/name/'case.json')
    report=check(request,LiSSARetriever())
    write_report(report,out/name)
    if expected:
        assert report['rule_checks'][0]['verdict']==expected, name
    else:
        assert any(d['code']=='unsupported_rule_or_syntax' for d in report['diagnostics']),name
        assert report['assessments'][0]['consistency']=='无法判断',name
    summary.append({'scenario':name,'rule_verdict':report['rule_checks'][0]['verdict'] if report['rule_checks'] else '无法判断',
                    'requirement_verdict':report['assessments'][0]['consistency'], 'report':str(out/name/'report.md')})
(out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=False,indent=2))
