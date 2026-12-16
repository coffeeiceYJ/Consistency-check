"""Conservative PlantUML use-case subset. Unread syntax is always reported."""
import re
from .sources import cite

TOKEN = r'(?:"[^"\n]+"|\([^\n)]+\)|:[^:\n]+:|[\w\u0080-\uffff.]+)'
RELATION = re.compile(rf'^\s*({TOKEN})\s*([<|o*]*[-.=]+(?:left|right|up|down)?[-.=]*[>|o*]*)\s*({TOKEN})(?:\s*:\s*(.*))?\s*$', re.I)


def unquote(value):
    return value[1:-1] if value[:1] in {'"', '(', ':'} else value


def parse_diagram(doc):
    result = {"id": doc["id"], "file": doc["file"], "elements": [], "relations": [],
              "groups": [], "notes": [], "diagnostics": [], "complete": True}
    aliases, stack, pending = {}, [], []
    in_comment = False
    block = None
    starts = ends = 0

    def warning(line, message):
        result["complete"] = False
        result["diagnostics"].append({"line": line, "message": message})

    def add(kind, label, alias, line):
        if alias in aliases:
            warning(line, "Duplicate element alias: " + alias)
            return aliases[alias]
        item = {"id": f'{doc["id"]}:E{len(result["elements"]) + 1}', "kind": kind,
                "label": label, "alias": alias, "groups": list(stack), "evidence": [cite(doc, line)]}
        result["elements"].append(item)
        aliases[alias] = item["id"]
        # Labels are lookup candidates only when unambiguous.
        return item["id"]

    def endpoint(token, line, groups):
        if token in aliases:
            return aliases[token]
        label = unquote(token)
        hits = [x["id"] for x in result["elements"] if x["label"] == label]
        if len(hits) == 1:
            return hits[0]
        if token.startswith('('):
            ident = add("usecase", label, token, line)
            result["elements"][-1]["groups"] = groups
            return ident
        if token.startswith(':'):
            ident = add("actor", label, token, line)
            result["elements"][-1]["groups"] = groups
            return ident
        warning(line, "Unresolved or ambiguous endpoint: " + token)
        return None

    for number, raw in enumerate(doc["lines"], 1):
        line = raw.strip()
        if block:
            block["lines"].append(raw)
            if (block["kind"] == "note" and line.lower() == "end note") or (block["kind"] == "style" and line == '}'):
                if block["kind"] == "note":
                    result["notes"].append({"id": f'{doc["id"]}:N{len(result["notes"]) + 1}',
                        "text": "\n".join(block["lines"]), "evidence": [cite(doc, block["start"], number)]})
                block = None
            continue
        if in_comment:
            if "'/" in line:
                in_comment = False
            continue
        if line.startswith("/'"):
            in_comment = "'/" not in line[2:]
            continue
        if not line or line.startswith("'"):
            continue
        if line.startswith('@startuml'):
            starts += 1
            if starts > 1:
                warning(number, "Multiple diagrams in one file are not supported; split the file")
            continue
        if line == '@enduml':
            ends += 1
            continue
        if re.match(r'^(skinparam|<style>)', line, re.I):
            if line.endswith('{'):
                block = {"kind": "style", "lines": [], "start": number}
            elif line.startswith('<style>'):
                warning(number, "Style block syntax not supported")
            continue
        if re.match(r'^(left to right direction|top to bottom direction|hide\b|show\b|title\b|caption\b|scale\b)', line, re.I):
            continue
        if line.startswith('note '):
            if re.match(r'^note\b.*?:\s*\S', line, re.I):
                result["notes"].append({"id": f'{doc["id"]}:N{len(result["notes"]) + 1}', "text": line, "evidence": [cite(doc, number)]})
            else:
                block = {"kind": "note", "lines": [raw], "start": number}
            continue
        group = re.match(rf'^(rectangle|package|frame)\s+({TOKEN})(?:\s+as\s+([\w]+))?\s*\{{\s*$', line, re.I)
        if group:
            item = {"id": f'{doc["id"]}:G{len(result["groups"]) + 1}', "label": unquote(group[2]),
                    "kind": group[1].lower(), "evidence": [cite(doc, number)]}
            result["groups"].append(item)
            stack.append(item["id"])
            continue
        if line == '}':
            if stack:
                stack.pop()
            else:
                warning(number, "Unmatched closing group")
            continue
        declaration = re.match(rf'^(actor|usecase)\s+({TOKEN})(?:\s+as\s+({TOKEN}))?(?:\s+<<[^>]+>>)?(?:\s+#[\w]+)?\s*$', line, re.I)
        implicit = re.match(rf'^(\([^\n)]+\)|:[^:\n]+:)(?:\s+as\s+([\w\u0080-\uffff]+))?\s*$', line)
        if declaration:
            kind = declaration[1].lower()
            first, second = declaration[2], declaration[3]
            # PlantUML also allows usecase ALIAS as "Displayed name".
            if second and second.startswith('"') and not first.startswith('"'):
                add(kind, unquote(second), unquote(first), number)
            else:
                add(kind, unquote(first), unquote(second or first), number)
            continue
        if implicit:
            add("usecase" if implicit[1].startswith('(') else "actor", unquote(implicit[1]), implicit[2] or implicit[1], number)
            continue
        relation = RELATION.match(line)
        if relation:
            pending.append((number, relation.groups(), list(stack)))
            continue
        warning(number, "Unsupported syntax: " + line[:100])
    if starts != 1 or ends != 1 or stack or block or in_comment:
        warning(len(doc["lines"]), "Unclosed or missing diagram/group/note/comment")
    for line, (left, arrow, right, label), groups in pending:
        source, target = endpoint(left, line, groups), endpoint(right, line, groups)
        kind = "association"
        stereotype = re.sub(r'[<>\s]', '', label or '').lower()
        if stereotype in {'include', 'extend'}:
            kind = stereotype
        if '|>' in arrow or '<|' in arrow:
            kind = "generalization"
        if '<' in arrow and '>' not in arrow:
            source, target = target, source
        if kind != 'association' and ('>' not in arrow and '<' not in arrow):
            warning(line, "Directed relationship has no arrow")
        if '<' in arrow and '>' in arrow:
            warning(line, "Bidirectional relationship semantics not supported")
        if source and target:
            result["relations"].append({"id": f'{doc["id"]}:L{len(result["relations"]) + 1}',
                "kind": kind, "source": source, "target": target, "label": label or "", "arrow": arrow,
                "evidence": [cite(doc, line)]})
    if not any(x["kind"] == 'usecase' for x in result["elements"]):
        warning(1, "No use-case element parsed")
    by_id = {x['id']: x for x in result['elements']}
    for item in result['elements']:
        if item['kind'] != 'usecase':
            continue
        item['role_hints'] = {
            'included_by': [r['source'] for r in result['relations'] if r['kind'] == 'include' and r['target'] == item['id']],
            'direct_actor_ids': sorted({other for r in result['relations'] if r['kind'] == 'association'
                for own, other in [(r['source'], r['target']), (r['target'], r['source'])]
                if own == item['id'] and by_id[other]['kind'] == 'actor'}),
            'note': '结构线索，不自动断定顶层目标或支持行为，需结合需求判断',
        }
    return result
