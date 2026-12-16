"""Endpoint-local multiplicities; arrows never swap physical end counts."""
from copy import deepcopy
import re


def parse_multiplicity(raw):
    value = raw.strip() if isinstance(raw, str) else ''
    out = {'raw': raw, 'status': 'unknown', 'lower': None, 'upper': None}
    if value == '*':
        return {**out, 'status': 'specified', 'lower': 0}
    match = re.fullmatch(r'(\d+)(?:\s*\.\.\s*(\d+|\*))?', value)
    if not match:
        if re.fullmatch(r'-?\d+\s*\.\.\s*(?:-?\d+|\*)|-\d+', value):
            out['status'] = 'invalid'
        return out
    lower = int(match[1])
    upper = None if match[2] == '*' else int(match[2] or match[1])
    return {**out, 'lower': lower, 'upper': upper,
            'status': 'invalid' if upper is not None and lower > upper else 'specified'}


def interval_text(interval):
    if interval.get('status') != 'specified':
        return '未明确展示' if interval.get('status') == 'unknown' else '非法数量'
    low, high = interval['lower'], interval['upper']
    return str(low) if high == low else f'{low}..{high if high is not None else "*"}'


def compare_intervals(expected, actual):
    if expected.get('status') != 'specified' or actual.get('status') != 'specified':
        return {'status': 'unknown', 'reason': '数量范围未完整明确，不能补造上下界'}
    lo, hi = expected['lower'], expected['upper']
    al, ah = actual['lower'], actual['upper']
    emax, amax = float('inf') if hi is None else hi, float('inf') if ah is None else ah
    status = ('equal' if (lo, hi) == (al, ah) else
              'too_permissive' if al <= lo and amax >= emax else
              'too_restrictive' if al >= lo and amax <= emax else 'different')
    descriptions = {'equal': '数量区间相同', 'too_permissive': '模型允许需求区间之外的数量',
                    'too_restrictive': '模型排除了需求明确允许的数量', 'different': '模型与需求允许的数量不同'}
    return {'status': status, 'reason': descriptions[status], 'expected': interval_text(expected), 'actual': interval_text(actual)}


def read_relation(relation, classes):
    if len(relation.get('ends', [])) != 2:
        return []
    left, right = relation['ends']
    return [f"每个{classes[a['class_id']]['label']}关联的{classes[b['class_id']]['label']}数量为 {interval_text(b['multiplicity'])}"
            for a, b in [(left, right), (right, left)]]


def endpoint_repair(doc, relation, endpoint_id, lower, upper):
    """Return a proposal, never edit inputs. Verify both ends by re-parsing."""
    failed = {'verified': False, 'limitation': '未生成可局部验证的端点修复；需人工确认'}
    if type(lower) is not int or lower < 0 or (upper is not None and (type(upper) is not int or upper < lower)):
        return failed
    end = next((x for x in relation['ends'] if x['id'] == endpoint_id), None)
    if not end or not end.get('multiplicity_span') or end['multiplicity']['status'] != 'specified':
        return failed
    line = relation['evidence'][0]['start_line']
    original = doc['lines'][line - 1]
    start, stop = end['multiplicity_span']
    replacement_count = interval_text({'status': 'specified', 'lower': lower, 'upper': upper})
    replacement = original[:start] + replacement_count + original[stop:]
    updated = deepcopy(doc)
    updated['lines'][line - 1] = replacement
    updated['text'] = '\n'.join(updated['lines'])
    from .domain_parser import parse_diagram
    parsed = parse_diagram(updated)
    revised = next((r for r in parsed['relations'] if r['evidence'][0]['start_line'] == line), None)
    if not revised or not parsed['complete'] or revised['kind'] != relation['kind']:
        return failed
    which = next(i for i, x in enumerate(relation['ends']) if x['id'] == endpoint_id)
    for i, (before, after) in enumerate(zip(relation['ends'], revised['ends'])):
        if before['class_id'] != after['class_id']:
            return failed
        wanted = (lower, upper) if i == which else (before['multiplicity']['lower'], before['multiplicity']['upper'])
        if (after['multiplicity']['lower'], after['multiplicity']['upper']) != wanted:
            return failed
    return {'verified': True, 'document_id': doc['id'], 'line': line, 'endpoint_id': endpoint_id,
            'original': original, 'replacement': replacement, 'lower': lower, 'upper': upper,
            'readings_after': read_relation(revised, {c['id']: c for c in parsed['elements']}),
            'limitation': '仅局部数量修改经重新解析验证；未证明需求提取、对应、适用条件或完整业务正确。单项建议需结合其他建议合并。'}


def combine_endpoint_repairs(doc, relation, edits):
    """Apply confirmed proposals to a copy and re-parse after each edit."""
    current = deepcopy(doc)
    latest = relation
    seen = {}
    for edit in edits:
        key = edit['endpoint_id']
        value = (edit['lower'], edit['upper'])
        if key in seen and seen[key] != value:
            return {'verified': False, 'limitation': '建议对同一端点有冲突，不能合并'}
        seen[key] = value
        proposal = endpoint_repair(current, latest, key, *value)
        if not proposal.get('verified'):
            return {'verified': False, 'limitation': '合并过程中局部重新解析校验未通过'}
        current['lines'][proposal['line'] - 1] = proposal['replacement']
        current['text'] = '\n'.join(current['lines'])
        from .domain_parser import parse_diagram
        latest = next(r for r in parse_diagram(current)['relations'] if r['id'] == relation['id'])
    if not edits:
        return {'verified': False, 'limitation': '无已确认端点建议'}
    return {'verified': True, 'document_id': doc['id'], 'line': proposal['line'], 'relation_id': relation['id'],
            'original': doc['lines'][proposal['line'] - 1], 'replacement': proposal['replacement'],
            'endpoint_ids': list(seen), 'readings_after': proposal['readings_after'],
            'limitation': '已合并并重新解析验证所列端点的局部数量修改；需求理解、对应和业务适用仍需确认，未修改输入文件。'}
