"""Exercise upstream parsers without calling any language model."""
import json
from pathlib import Path
from model_evaluation.llm_correctness.puml_utilities import puml_utilities as puml

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT.parent / 'references/MCeT/model_evaluation/model_evaluation'

def probe(name, source, diagram_type):
    try:
        graph = puml.puml_to_network_graph(source, diagram_type, isFileName=False)
        return {'name': name, 'diagram_type': diagram_type, 'status': 'parsed',
                'graph': graph.to_string()}
    except Exception as exc:
        return {'name': name, 'diagram_type': diagram_type, 'status': 'failed',
                'error': str(exc)}

results = [probe(str(p.relative_to(UPSTREAM)), p.read_text(encoding='utf-8'), 'sequence')
           for p in sorted((UPSTREAM / 'Ferrari').glob('*.puml'))]
for relative,diagram_type in [
        ('wrong-order/model.puml','activity'),
        ('correct-order/model.puml','activity'),
        ('sequence-wrong/model.puml','sequence'),
        ('multi-diagram/class.puml','class'),
        ('multi-diagram/state.puml','state')]:
    p=ROOT/'test-cases'/relative
    results.append(probe(relative, p.read_text(encoding='utf-8'), diagram_type))
out = ROOT / 'outputs/mcet-parser-probe.json'
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'parsed': sum(r['status']=='parsed' for r in results),
                  'total': len(results), 'report': str(out)}, ensure_ascii=False))
for r in results:
    if r['status'] == 'failed':
        print(r['name'], r['error'][:350])
