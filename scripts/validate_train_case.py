"""Offline validation only: load, regression tests, PlantUML, LiSSA and exports.

Run from any directory with the project's Python. No credential is read or used.
Reports are written to a new timestamped directory in outputs/.
"""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from reqcheck.inputs import load_request
from reqcheck.prompts import payload


def main():
    case = ROOT / 'test-cases/train-ticket'
    output = ROOT / 'outputs' / ('train-ticket-validation-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    output.mkdir(parents=True)
    request = load_request(case / 'case.json')
    provenance = json.loads((case / 'provenance.json').read_text(encoding='utf-8'))
    original = Path(provenance['original_model']['file'])
    source_unchanged = (hashlib.sha256(original.read_bytes()).hexdigest() == provenance['original_model']['sha256']) if original.exists() else None
    env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src'), 'PYTHONUTF8': '1'}

    def run(name, command):
        result = subprocess.run([str(x) for x in command], cwd=ROOT, env=env,
                                capture_output=True, encoding='utf-8', errors='replace', timeout=180)
        (output / (name+'.log')).write_text(result.stdout+result.stderr, encoding='utf-8')
        return result.returncode

    tests = run('unittest', [sys.executable, '-m', 'unittest', 'discover', '-s', ROOT / 'tests', '-v'])
    # This Java works with the installed Java-8-compatible PlantUML bundle.
    java = Path('D:/java/jdk1.8.0_202/bin/java.exe')
    jar = WORKSPACE / 'PlatoPlugin/PLATO/backend/src/utils/plantuml-java8-1.2026.9.jar'
    syntax = run('plantuml-syntax', [java, '-Dfile.encoding=UTF-8', '-jar', jar, '--check-syntax', case / 'models'])
    render = run('plantuml-render', [java, '-Dfile.encoding=UTF-8', '-jar', jar, '--png', '--output-dir', output / 'previews', case / 'models'])
    offline = run('offline-check', [sys.executable, '-m', 'reqcheck', '--input', case / 'case.json', '--mode', 'rules', '--output', output / 'offline-report'])
    report_path = output / 'offline-report/report.json'
    report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else {}
    assessments = report.get('assessments', [])
    summary = {
        'kind': 'offline-validation-not-live-semantic-test',
        'requirements': len(request.requirements), 'diagrams': len(request.models),
        'types': sorted({m.diagram_type for m in request.models}),
        'holistic_payload_chars': len(json.dumps(payload('holistic', request.requirements, request.models), ensure_ascii=False)),
        'unittest_exit': tests, 'plantuml_syntax_exit': syntax, 'plantuml_render_exit': render,
        'preview_count': len(list((output / 'previews').glob('*.png'))),
        'offline_exit': offline, 'offline_run_status': report.get('run_status'),
        'offline_assessments': len(assessments),
        'offline_all_unknown': len(assessments) == 16 and all(a['consistency'] == '无法判断' for a in assessments),
        'retrieval_links': len(report.get('links', [])),
        'retrieval_failed': any(d['code'] == 'retrieval_failed' for d in report.get('diagnostics', [])),
        'model_calls': report.get('provenance', {}).get('calls'),
        'original_source_unchanged': source_unchanged,
        'live_model_tested': False,
    }
    (output / 'validation.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'output': str(output), **summary}, ensure_ascii=False, indent=2))
    passed = (tests == syntax == render == 0 and offline == 3 and summary['preview_count'] == 6
              and summary['offline_all_unknown'] and not summary['retrieval_failed']
              and summary['model_calls'] == 0 and source_unchanged is not False)
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
