"""Conservative sequence/activity/state PlantUML subsets.

Unrecognized syntax always creates a diagnostic; incomplete parsing never
supports a definitive absence finding. No renderer or remote include is run.
"""
import re

TOKEN = r'(?:"[^"\n]+"|[\w\u0080-\uffff.$]+)'


def unquote(text):
    return text[1:-1] if text.startswith('"') and text.endswith('"') else text


class Builder:
    def __init__(self, document, model_type):
        self.doc = document
        self.out = {"id": document["id"], "model_type": model_type, "name": document["name"],
                    "elements": [], "diagnostics": [], "complete": True}
        self.starts = self.ends = 0

    def warn(self, line, message):
        self.out["complete"] = False
        self.out["diagnostics"].append({"line": line, "message": message})

    def add(self, kind, name, line, **properties):
        from .contracts import citation
        item = {"id": f"{self.doc['id']}:E{len(self.out['elements'])+1}", "kind": kind,
                "name": name, "original_name": name, "properties": properties,
                "evidence": [citation(self.doc, line)]}
        self.out["elements"].append(item)
        return item

    def lines(self):
        comment = False
        for n, raw in enumerate(self.doc["text"].splitlines(), 1):
            text = raw.strip()
            if comment:
                comment = "'/" not in text
                continue
            if text.startswith("/'"):
                comment = "'/" not in text[2:]
                continue
            if not text or text.startswith("'"):
                continue
            if text.startswith("@startuml"):
                self.starts += 1
                continue
            if text == "@enduml":
                self.ends += 1
                continue
            if re.match(r'^(title\b|caption\b|autonumber\b|hide footbox$|left to right direction$)', text, re.I):
                continue
            yield n, text
        if comment:
            self.warn(1, "Unclosed block comment")

    def finish(self):
        if self.starts != 1 or self.ends != 1:
            self.warn(1, "Expected exactly one @startuml / @enduml pair")
        # Content outside the pair is rejected rather than silently accepted.
        lines = [x.strip() for x in self.doc["text"].splitlines()]
        starts = [i for i, x in enumerate(lines) if x.startswith("@startuml")]
        ends = [i for i, x in enumerate(lines) if x == "@enduml"]
        if starts and ends:
            if starts[0] >= ends[0] or any(x and not x.startswith("'") for x in lines[:starts[0]] + lines[ends[0]+1:]):
                self.warn(1, "Unexpected content outside diagram boundaries")
        return self.out


def sequence(document):
    b = Builder(document, "SequenceDiagram")
    aliases, stack = {}, []
    order = 0

    def lifeline(token, n, declared=False, subtype="participant"):
        key = unquote(token)
        if key not in aliases:
            aliases[key] = b.add("lifeline", key, n, subtype=subtype)["id"]
        elif declared:
            b.warn(n, "Duplicate lifeline alias: " + key)
        return aliases[key]

    for n, text in b.lines():
        match = re.fullmatch(rf'(participant|actor|boundary|control|entity|database|collections|queue)\s+({TOKEN})(?:\s+as\s+({TOKEN}))?', text, re.I)
        if match:
            first, second = match[2], match[3]
            name, alias = (unquote(second), unquote(first)) if second and second.startswith('"') else (unquote(first), unquote(second or first))
            if alias in aliases:
                b.warn(n, "Duplicate lifeline alias: " + alias)
            else:
                aliases[alias] = b.add("lifeline", name, n, subtype=match[1].lower())["id"]
            continue
        match = re.fullmatch(r'(alt|opt|loop|critical|group)\s*(.*)', text, re.I)
        if match:
            item = b.add("combined_fragment", match[2].strip() or match[1], n,
                         subtype=match[1].lower(), guard=match[2].strip().strip('[]'),
                         parent=stack[-1]["id"] if stack else "", branch=0)
            stack.append({"id": item["id"], "branch": 0, "guard": match[2].strip().strip('[]'),
                          "subtype": match[1].lower()})
            continue
        match = re.fullmatch(r'else\s*(.*)', text, re.I)
        if match:
            if not stack or stack[-1]["subtype"] != "alt":
                b.warn(n, "else outside alt")
            else:
                stack[-1]["branch"] += 1
                stack[-1]["guard"] = match[1].strip().strip('[]')
                b.add("operand", stack[-1]["guard"] or "else", n,
                      fragment=stack[-1]["id"], branch=stack[-1]["branch"], guard=stack[-1]["guard"])
            continue
        if text == "end":
            if not stack:
                b.warn(n, "Unmatched fragment end")
            else:
                stack.pop()
            continue
        match = re.fullmatch(rf'({TOKEN})\s*(<?[-.]+(?:>>?|\|>)|<<?[-.]+)\s*({TOKEN})\s*:\s*(.+)', text)
        if match:
            source, arrow, target, name = match.groups()
            source_id, target_id = lifeline(source, n), lifeline(target, n)
            if arrow.startswith('<'):
                source_id, target_id = target_id, source_id
            order += 1
            guard = re.match(r'^\[([^\]]+)\]\s*(.*)', name)
            b.add("message", guard[2] if guard else name, n, source=source_id, target=target_id,
                  message_type="reply" if '--' in arrow or '..' in arrow else "asynchronous" if '>>' in arrow or '<<' in arrow else "synchronous",
                  order=order, guard=guard[1] if guard else "", contexts=[dict(s) for s in stack])
            continue
        b.warn(n, "Unsupported sequence syntax: " + text[:120])
    if stack:
        b.warn(1, "Unclosed combined fragment")
    if not any(e["kind"] == "message" for e in b.out["elements"]):
        b.warn(1, "No messages parsed")
    return b.finish()


def activity(document):
    b = Builder(document, "ActivityDiagram")
    frontier, stack = [], []
    lane = ""
    # Frontier pairs carry a guard until the next edge is created.
    def connect(item, n, edge_kind="control_flow"):
        nonlocal frontier
        for previous, guard in frontier:
            b.add(edge_kind, guard, n, source=previous, target=item["id"], guard=guard)
        frontier = [(item["id"], "")]

    for n, text in b.lines():
        if re.fullmatch(r'\|[^|]+\|', text):
            lane = text.strip('|')
            b.add("swimlane", lane, n)
            continue
        if text.lower() in ("start", "stop", "end"):
            kind = "initial" if text.lower() == "start" else "final"
            item = b.add(kind, kind, n, swimlane=lane)
            connect(item, n)
            if kind == "final":
                frontier = []
            continue
        if text.startswith(':') and text.endswith(';'):
            action = text[1:-1].strip()
            # Optional explicit object annotations are parsed, never inferred:
            # :Release slot {in:Reservation; out:TimeSlot};
            annotation = re.search(r'\s*\{in:([^;{}]*);\s*out:([^{}]*)\}$', action)
            inputs, outputs = [], []
            if annotation:
                inputs = [x.strip() for x in annotation[1].split(',') if x.strip()]
                outputs = [x.strip() for x in annotation[2].split(',') if x.strip()]
                action = action[:annotation.start()]
            item = b.add("action", action, n, swimlane=lane, inputs=inputs, outputs=outputs)
            connect(item, n)
            continue
        match = re.fullmatch(r'if\s*\((.*)\)\s*then(?:\s*\((.*)\))?', text, re.I)
        if match:
            item = b.add("decision", match[1], n, guard=match[1], swimlane=lane)
            connect(item, n)
            stack.append({"type": "if", "decision": item["id"], "ends": [], "else": False})
            frontier = [(item["id"], match[2] or match[1])]
            continue
        match = re.fullmatch(r'else(?:\s*\((.*)\))?', text, re.I)
        if match:
            if not stack or stack[-1]["type"] != "if" or stack[-1]["else"]:
                b.warn(n, "Invalid activity else")
            else:
                s = stack[-1]
                s["ends"].extend(frontier)
                s["else"] = True
                frontier = [(s["decision"], match[1] or "else")]
            continue
        if text.lower() == "endif":
            if not stack or stack[-1]["type"] != "if":
                b.warn(n, "endif without if")
            else:
                s = stack.pop()
                frontier = s["ends"] + frontier + ([] if s["else"] else [(s["decision"], "else")])
                connect(b.add("merge", "merge", n, swimlane=lane), n)
            continue
        if text.lower() == "fork":
            item = b.add("fork", "fork", n, swimlane=lane)
            connect(item, n)
            stack.append({"type": "fork", "fork": item["id"], "ends": []})
            continue
        if text.lower() == "fork again":
            if not stack or stack[-1]["type"] != "fork":
                b.warn(n, "fork again outside fork")
            else:
                stack[-1]["ends"].extend(frontier)
                frontier = [(stack[-1]["fork"], "")]
            continue
        if text.lower() == "end fork":
            if not stack or stack[-1]["type"] != "fork":
                b.warn(n, "end fork outside fork")
            else:
                s = stack.pop()
                frontier = s["ends"] + frontier
                connect(b.add("join", "join", n, swimlane=lane), n)
            continue
        # Explicit object nodes/flows support data without guessing from verbs.
        match = re.fullmatch(r'object\s+"([^"]+)"\s+as\s+(\w+)', text)
        if match:
            b.add("object", match[1], n, alias=match[2])
            continue
        match = re.fullmatch(r'(\w+)\s*-->\s*(\w+)\s*:\s*object\s*(.*)', text)
        if match:
            index = {e["properties"].get("alias", e["name"]): e["id"] for e in b.out["elements"]}
            if match[1] not in index or match[2] not in index:
                b.warn(n, "Unresolved object-flow endpoint")
            else:
                b.add("object_flow", match[3], n, source=index[match[1]], target=index[match[2]], guard="")
            continue
        b.warn(n, "Unsupported activity syntax: " + text[:120])
    if stack:
        b.warn(1, "Unclosed decision/fork")
    if not any(e["kind"] == "initial" for e in b.out["elements"]) or not any(e["kind"] == "final" for e in b.out["elements"]):
        b.warn(1, "Activity needs start and stop/end")
    return b.finish()


def state_machine(document):
    b = Builder(document, "StateMachineDiagram")
    aliases, pending = {}, []
    def state(token, n):
        name = unquote(token)
        if name not in aliases:
            aliases[name] = b.add("state", name, n)["id"]
        return aliases[name]
    for n, text in b.lines():
        match = re.fullmatch(rf'state\s+({TOKEN})(?:\s+as\s+({TOKEN}))?', text, re.I)
        if match:
            first, second = match[1], match[2]
            name, alias = (unquote(second), unquote(first)) if second and second.startswith('"') else (unquote(first), unquote(second or first))
            if alias in aliases:
                b.warn(n, "Duplicate state alias: " + alias)
            else:
                aliases[alias] = b.add("state", name, n)["id"]
            continue
        match = re.fullmatch(rf'({TOKEN}|\[\*\])\s*(<?-+>?)\s*({TOKEN}|\[\*\])(?:\s*:\s*(.*))?', text)
        if match and ('>' in match[2] or '<' in match[2]):
            pending.append((n, match.groups()))
            continue
        b.warn(n, "Unsupported state syntax: " + text[:120])
    initials, finals = {}, {}
    for n, (left, arrow, right, label) in pending:
        if arrow.startswith('<'):
            left, right = right, left
        if left == '[*]':
            if not initials:
                initials['id'] = b.add("initial", "initial", n)["id"]
            source = initials['id']
        else:
            source = state(left, n)
        if right == '[*]':
            if not finals:
                finals['id'] = b.add("final", "final", n)["id"]
            target = finals['id']
        else:
            target = state(right, n)
        label = label or ""
        event_guard, sep, effect = label.partition('/')
        guard = re.search(r'\[([^\]]*)\]', event_guard)
        event = re.sub(r'\[[^\]]*\]', '', event_guard).strip()
        b.add("transition", event or effect.strip() or "transition", n, source=source, target=target,
              event=event, guard=guard[1] if guard else "", effect=effect.strip() if sep else "")
    if not initials:
        b.warn(1, "State machine initial state not specified")
    return b.finish()
