"""Conservative PlantUML conceptual class subset, with visible unread syntax."""
import re
from .sources import cite
from .quantity import parse_multiplicity

TOKEN = r'(?:"[^"\n]+"|[\w\u0080-\uffff.$]+)'
DECL = re.compile(rf'^(abstract\s+class|class|entity|interface|enum|datatype)\s+({TOKEN})(?:\s+as\s+({TOKEN}))?(?:\s+<<([^>]+)>>)?(?:\s+#[\w]+)?\s*(?:\{{(.*))?$', re.I)
REL = re.compile(rf'^\s*(?P<left>{TOKEN})\s*(?:"(?P<lm>[^"\n]*)"\s*)?(?P<arrow>[<|o*]*[-.]+(?:left|right|up|down)?[-.]*[>|o*]*)\s*(?:"(?P<rm>[^"\n]*)"\s*)?(?P<right>{TOKEN})(?:\s*:\s*(?P<label>.*))?\s*$', re.I)


def unquote(value):
    return value[1:-1] if value.startswith('"') and value.endswith('"') else value


def end_label(raw, span):
    """Recognize a role and count separated by PlantUML's escaped newline."""
    if raw is None:
        return '', parse_multiplicity(None), None
    # Explicit split preserves offsets; arbitrary prose is never a count.
    if '\\n' in raw:
        parts = list(re.finditer(r'(?:^|\\n)(.*?)(?=\\n|$)', raw))
        candidates = [(m[1], m.start(1)) for m in parts]
    else:
        candidates = [(raw, 0)]
    counts = [(text, offset, parse_multiplicity(text)) for text, offset in candidates
              if parse_multiplicity(text)['status'] != 'unknown']
    if len(counts) == 1:
        text, offset, count = counts[0]
        trim = len(text) - len(text.lstrip())
        count_span = [span[0] + offset + trim, span[0] + offset + len(text.rstrip())]
        role = ' '.join(text.strip() for text, other_offset in candidates if other_offset != offset)
        return role, count, count_span
    return raw.replace('\\n', ' ').strip(), parse_multiplicity(raw), None


def parse_diagram(doc):
    out = {'id': doc['id'], 'file': doc['file'], 'elements': [], 'attributes': [], 'operations': [],
           'relations': [], 'notes': [], 'groups': [], 'diagnostics': [], 'complete': True}
    aliases, pending, groups = {}, [], []
    active = block = None
    comment = False
    starts = ends = 0

    def warn(number, text):
        out['complete'] = False
        out['diagnostics'].append({'line': number, 'message': text})

    def member(raw, number):
        nonlocal active
        text = raw.strip()
        if not text or text.startswith("'") or re.fullmatch(r'[-=.]{2,}.*', text):
            return
        if ';' in text or '{' in text.replace('{static}', '').replace('{abstract}', '').replace('{field}', '').replace('{method}', ''):
            warn(number, 'Unsupported compound/member modifier syntax: ' + text[:80])
            return
        operation = '{method}' in text or ('(' in text and '{field}' not in text)
        clean = re.sub(r'\{(?:static|abstract|field|method)\}', '', text).strip()
        visibility = clean[0] if clean[:1] in {'+', '-', '#', '~'} else ''
        clean = clean.lstrip('+-#~').strip()
        name, sep, value_type = clean.partition(':')
        kind = 'operation' if operation else 'enum_value' if active['kind'] == 'enum' else 'attribute'
        name = name.strip()
        if not name:
            warn(number, 'Empty member')
            return
        key = 'operations' if operation else 'attributes'
        type_text = value_type.strip() if sep else ''
        attr_range = re.search(r'\[([^\]]+)\]', type_text)
        item = {'id': f"{doc['id']}:{'O' if operation else 'A'}{len(out[key]) + 1}",
                'kind': kind, 'owner': active['id'], 'label': name.lstrip('/'), 'raw': text,
                'type': re.sub(r'\[[^\]]+\]', '', type_text).strip(), 'derived': name.startswith('/'),
                'multiplicity': parse_multiplicity(attr_range[1] if attr_range else None),
                'static': '{static}' in text, 'visibility': visibility, 'evidence': [cite(doc, number)]}
        out[key].append(item)

    for number, original in enumerate(doc['lines'], 1):
        text = original.strip()
        if block:
            block['lines'].append(original)
            if (block['kind'] == 'note' and text.lower() == 'end note') or (block['kind'] == 'style' and text == '}'):
                if block['kind'] == 'note':
                    out['notes'].append({'id': f"{doc['id']}:N{len(out['notes']) + 1}", 'text': '\n'.join(block['lines']),
                                         'target': block['target'], 'evidence': [cite(doc, block['start'], number)]})
                block = None
            continue
        if comment:
            if "'/" in text:
                comment = False
            continue
        if text.startswith("/'"):
            comment = "'/" not in text[2:]
            continue
        if not text or text.startswith("'"):
            continue
        if active:
            if text == '}':
                active = None
            else:
                member(original, number)
            continue
        if text.startswith('@startuml'):
            starts += 1
            continue
        if text == '@enduml':
            ends += 1
            continue
        if re.match(r'^(skinparam)\b', text, re.I):
            if text.endswith('{'):
                block = {'kind': 'style', 'lines': [], 'start': number, 'target': None}
            continue
        if re.match(r'^(title\b|caption\b|hide\b|show\b|scale\b|left to right direction|top to bottom direction)', text, re.I):
            continue
        if text.lower().startswith('note '):
            target = None
            target_match = re.search(r'\bof\s+([^\s:]+)', text, re.I)
            if target_match:
                target = aliases.get(target_match[1])
            if re.match(r'^note\s+on\s+link\b', text, re.I) and pending:
                target = 'line:' + str(pending[-1][0])
            if ':' in text:
                out['notes'].append({'id': f"{doc['id']}:N{len(out['notes']) + 1}", 'text': text,
                                     'target': target, 'evidence': [cite(doc, number)]})
            else:
                block = {'kind': 'note', 'lines': [original], 'start': number, 'target': target}
            continue
        group = re.match(rf'^(package|namespace|rectangle|frame)\s+({TOKEN})(?:\s+as\s+({TOKEN}))?\s*\{{$', text, re.I)
        if group:
            ident = f"{doc['id']}:G{len(out['groups']) + 1}"
            out['groups'].append({'id': ident, 'kind': group[1], 'label': unquote(group[2]), 'evidence': [cite(doc, number)]})
            groups.append(ident)
            continue
        if text == '}':
            if groups:
                groups.pop()
            else:
                warn(number, 'Unmatched closing brace')
            continue
        match = DECL.match(text)
        if match:
            kind, first, second, stereo, tail = match.groups()
            label, alias = (unquote(second), unquote(first)) if second and second.startswith('"') and not first.startswith('"') else (unquote(first), unquote(second or first))
            if alias in aliases:
                warn(number, 'Duplicate class alias: ' + alias)
                continue
            active = {'id': f"{doc['id']}:C{len(out['elements']) + 1}", 'kind': kind.lower().replace('abstract class', 'class'),
                      'abstract': kind.lower().startswith('abstract'), 'label': label, 'alias': alias,
                      'stereotype': stereo or '', 'groups': list(groups), 'evidence': [cite(doc, number)]}
            aliases[alias] = active['id']
            out['elements'].append(active)
            if tail is None:
                active = None
            elif tail.rstrip().endswith('}'):
                if tail.rstrip()[:-1].strip():
                    member(tail.rstrip()[:-1], number)
                active = None
            elif tail.strip():
                member(tail, number)
            continue
        match = REL.match(original)
        if match:
            pending.append((number, match))
            continue
        warn(number, 'Unsupported syntax: ' + text[:100])

    if starts != 1 or ends != 1 or active or groups or block or comment:
        warn(max(1, len(doc['lines'])), 'Expected one closed diagram; unclosed class/group/note/comment or multiple diagrams')
    labels = {}
    for c in out['elements']:
        labels.setdefault(c['label'], []).append(c['id'])
    for number, match in pending:
        pair = []
        for field in ['left', 'right']:
            value = unquote(match[field])
            ident = aliases.get(value)
            if not ident and len(labels.get(value, [])) == 1:
                ident = labels[value][0]
            pair.append(ident)
        if not all(pair):
            warn(number, 'Unresolved/ambiguous relation endpoint; implicit classes are not inferred')
            continue
        arrow = match['arrow']
        if '<|' in arrow or '|>' in arrow:
            kind = 'realization' if '.' in arrow else 'generalization'
        elif '*' in arrow:
            kind = 'composition'
        elif 'o' in arrow.replace('down', ''):
            kind = 'aggregation'
        elif '.' in arrow:
            kind = 'dependency'
        else:
            kind = 'association'
        ident = f"{doc['id']}:L{len(out['relations']) + 1}"
        relation = {'id': ident, 'kind': kind, 'label': match['label'] or '', 'arrow': arrow,
                    'ends': [], 'evidence': [cite(doc, number)]}
        for i, field in enumerate(['lm', 'rm']):
            raw = match[field]
            role, multiplicity, multiplicity_span = end_label(raw, match.span(field))
            relation['ends'].append({'id': ident + (':left' if i == 0 else ':right'), 'kind': 'association_end',
                'class_id': pair[i], 'side': 'left' if i == 0 else 'right', 'role': role,
                'multiplicity': multiplicity, 'multiplicity_span': multiplicity_span,
                'evidence': [cite(doc, number)]})
        if kind in {'generalization', 'realization'}:
            relation.update({'specific': pair[1] if '<|' in arrow else pair[0], 'general': pair[0] if '<|' in arrow else pair[1]})
        out['relations'].append(relation)
        for note in out['notes']:
            if note['target'] == 'line:' + str(number):
                note['target'] = ident
    if not out['elements']:
        warn(1, 'No conceptual class parsed')
    return out
