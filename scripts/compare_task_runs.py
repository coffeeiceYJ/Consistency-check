"""Paid cold-run comparison. Expected answers are read only after report writing."""
import argparse
from datetime import datetime
import json
from pathlib import Path

from reqcheck.inputs import load_request
from reqcheck.pipeline import check
from reqcheck.model_client import JSONModelClient
from reqcheck.retrieval import LiSSARetriever
from reqcheck.reporting import write_report


def evaluate(report,expected):
    found=[]
    for fault in expected.get('known_faults',[]):
        matches=[i for i in report['issues'] if i['model_id']==fault['model_id'] and fault['requirement_id'] in i['requirement_ids']
                 and i.get('location') and any(i['location']['start_line']<=n<=i['location']['end_line'] for n in fault['anchor_lines'])]
        found.append({**fault,'matching_issue_ids':[i['id'] for i in matches]})
    classified={(p['requirement_id'],p['model_id']) for p in report['classified_links'] if p['decision']!='no'}
    final={(p['requirement_id'],p['model_id']) for p in report['links']}
    mandatory={tuple(p) for p in expected.get('mandatory_links',[])}
    unrelated={tuple(p) for p in expected.get('unrelated_links',[])}
    stages={}
    for call in report['call_records']:
        row=stages.setdefault(call['stage'],{'attempts':0,'cache_hits':0,'total_tokens':0})
        row['attempts']+=1;row['cache_hits']+=int(call['cache_hit']);row['total_tokens']+=call.get('usage_delta',{}).get('total_tokens',0)
    return {'run_status':report['run_status'],'provenance':report['provenance'],
        'candidate_pairs':len(report['candidate_links']),'classified_retained_pairs':len(classified),'final_pairs':len(final),
        'mandatory_retained_after_classification':len(mandatory&classified) if report['classified_links'] else None,'mandatory_count':len(mandatory),
        'mandatory_missing_final':[list(p) for p in sorted(mandatory-final)],
        'explicitly_unrelated_excluded':len(unrelated-classified) if report['classified_links'] else None,'explicitly_unrelated_count':len(unrelated),
        'fault_location_matches':found,'faults_matched':sum(bool(f['matching_issue_ids']) for f in found),
        'business_issue_count':len(report['issues']),'quality_note_count':len(report['quality_notes']),
        'failures':report['execution_failures'],'stages':stages,
        'limitations':'位置命中仍需核对具体语义和需求依据；人工关联标签不是完整真值，不报告通用准确率。'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--routing',choices=['auto','classified','all','both'],default='both')
    parser.add_argument('--endpoint',default='https://api.deepseek.com/chat/completions')
    parser.add_argument('--model',default='deepseek-flash')
    args=parser.parse_args()
    root=args.output or Path('outputs')/('task-comparison-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    root.mkdir(parents=True,exist_ok=False)
    summaries={};reports={}
    for mode in (['classified','all'] if args.routing=='both' else [args.routing]):
        request=load_request(args.input)
        request.options.update(check_strategy='task_based',routing_mode=mode)
        client=JSONModelClient(args.endpoint,args.model,max_tokens=request.options.get('max_output_tokens',12000),
            timeout=request.options.get('model_timeout_seconds',180),thinking_mode=request.options.get('model_thinking','auto'))
        retriever=LiSSARetriever()
        def progress(event):print(json.dumps({'routing':mode,**event},ensure_ascii=False),flush=True)
        report=check(request,retriever,client,progress=progress,cache_dir=None)
        write_report(report,root/mode)
        reports[mode]=report
        expected=json.loads((args.input.parent/'expected.json').read_text(encoding='utf-8'))
        summaries[mode]=evaluate(report,expected)
        (root/'evaluation.json').write_text(json.dumps(summaries,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'routing':mode,'status':report['run_status'],'report':str(root/mode/'report.md'),
                         'calls':client.calls,'usage':client.usage},ensure_ascii=False),flush=True)
    if len(reports)==2:
        summaries['comparison']={'same_input_snapshot':reports['classified']['inputs']==reports['all']['inputs'],
            'same_prepared_checkpoints':reports['classified']['checkpoints']==reports['all']['checkpoints'],
            'note':'同输入同模型冷启动，各自计入全部阶段；不能据单次结果宣称普遍节省或提高准确率。'}
        (root/'evaluation.json').write_text(json.dumps(summaries,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Evaluation: '+str(root/'evaluation.json'),flush=True)


if __name__=='__main__':main()
