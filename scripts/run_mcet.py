"""Run the unmodified upstream sequence checker with credentials in memory.

This is a reproduction adapter, not the future multi-diagram checker.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT.parent / 'references/MCeT/model_evaluation/model_evaluation'

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--requirement', type=Path, default=ROOT/'test-cases/sequence-wrong/requirements.txt')
    parser.add_argument('--diagram', type=Path, default=ROOT/'test-cases/sequence-wrong/model.puml')
    parser.add_argument('--endpoint', required=True, help='Full HTTPS chat/completions endpoint')
    parser.add_argument('--model', required=True)
    parser.add_argument('--key-env', default='DEEPSEEK_API_KEY')
    parser.add_argument('--votes', type=int, default=3)
    parser.add_argument('--preflight', action='store_true', help='Prepare upstream checkers without network calls')
    args = parser.parse_args()
    if not args.endpoint.startswith('https://'):
        parser.error('Use an HTTPS endpoint.')
    if args.votes < 3:
        parser.error('The upstream holistic checker requires at least three answers.')
    key = 'DUMMY-PREFLIGHT' if args.preflight else os.environ.get(args.key_env)
    if not key:
        parser.error(f'Set {args.key_env} in this terminal first; do not put it in command arguments.')
    for p in (args.requirement, args.diagram):
        if not p.is_file():
            parser.error(f'File not found: {p}')
    config = json.loads((UPSTREAM/'config_mcet_seq.json').read_text(encoding='utf-8'))
    config['api_key'] = key
    config['server_proxy'] = {}
    config['llm_config']['server'] = args.endpoint
    config['llm_config']['model'] = args.model
    config['num_votes'] = args.votes
    config['num_retries'] = 2
    config['parallel'] = False
    for experiment in config['experiments']:
        for value in experiment.values():
            value['prompts'] = [str(UPSTREAM/p) for p in value['prompts']]
    sys.path.insert(0, str(UPSTREAM))
    from model_evaluation.llm_correctness import utils
    from model_evaluation.llm_correctness import combine_atom_check_issues as combine_atom
    from model_evaluation.llm_correctness import combine_holistic_req_atom_check_issues as combine_holistic
    import requests
    import mcet_sequence
    original_parse = utils.parse_json_file
    original_post = requests.post
    original_atom_read = combine_atom.read_json_file
    original_holistic_read = combine_holistic.read_json_file
    marker = '__in_memory_mcet_config__'
    utils.parse_json_file = lambda path: config if path == marker else original_parse(path)
    combine_atom.read_json_file = lambda path: config if path == marker else original_atom_read(path)
    combine_holistic.read_json_file = lambda path: config if path == marker else original_holistic_read(path)
    def verified_post(*pos, **kwargs):
        # Upstream disables TLS verification; this adapter always enables it.
        kwargs['verify'] = True
        kwargs['timeout'] = (20, 120)
        return original_post(*pos, **kwargs)
    requests.post = verified_post
    output = ROOT/'outputs'/('mcet-live-'+uuid.uuid4().hex[:12])
    output.mkdir(parents=True)
    try:
        if args.preflight:
            for cls, name in [(mcet_sequence.RequirementCheck, 'requirement_correction'),
                              (mcet_sequence.HolisticCheck, 'holistic_check_feedback'),
                              (mcet_sequence.MessageCorrectnessOneShotCheck, 'message_correctness_feedback')]:
                checker = cls(marker, name, req_in_file=str(args.requirement.resolve()),
                              puml_in_file=str(args.diagram.resolve()), out_dir=str(output))
                checker.prepare_data(0)
                print('Prepared:', name)
            assert combine_atom.read_json_file(marker) is config
            assert combine_holistic.read_json_file(marker) is config
            print('Preflight passed; no model was called.')
            return
        mcet_sequence.main(argparse.Namespace(
            config_path=marker, requirement=str(args.requirement.resolve()),
            puml=str(args.diagram.resolve()), output_directory=str(output)))
    finally:
        utils.parse_json_file = original_parse
        combine_atom.read_json_file = original_atom_read
        combine_holistic.read_json_file = original_holistic_read
        requests.post = original_post
        config['api_key'] = ''

if __name__ == '__main__':
    main()
