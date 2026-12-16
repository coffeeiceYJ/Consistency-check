"""Build explicit human-authored fixtures; never an LLM or extraction substitute."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from consistency_check.contracts import citation
from consistency_check.requirements import make_document

DEST = ROOT / "examples" / "meeting-room"
DEST.mkdir(parents=True, exist_ok=True)
text = (DEST / "requirements.md").read_text(encoding="utf-8")
lines = []
for number, line in enumerate(text.splitlines(), 1):
    prefix, separator, requirement = line.partition(". ")
    if prefix != str(number) or not separator or not requirement.strip():
        raise ValueError(f"Expected numbered business requirement on line {number}")
    lines.append(requirement)
doc = make_document("requirements.md", text, document_id="REQ-DOC-1")
requirements = []
for i, line in enumerate(lines, 1):
    requirements.append({"id": f"R{i:03d}", "text": line, "original_text": line,
        "actor": "User" if i in (1, 2, 3, 8) else "DepartmentApprover" if i == 5 else "System",
        "action": {1:"ApplyReservation", 2:"QueryRoom", 3:"CancelReservation", 5:"CrossDepartmentApproval",
                   7:"ReleaseRejectedSlot", 8:"ReleaseCancelledSlot", 9:"FinalAvailabilityCheck"}.get(i, ""),
        "business_objects": ["Reservation", "MeetingRoom", "TimeSlot"], "preconditions": [],
        "postconditions": [], "conditions": [], "constraints": [],
        "source": [citation(doc, i)], "origin": "Explicit", "review_status": "Confirmed", "expectations": []})


def expectation(number, ident, model, rule, subject, target=("", ""), value="", context=""):
    row = requirements[number-1]
    row["expectations"].append({"id": ident, "model_type": model, "rule": rule,
        "subject": dict(zip(("kind", "name"), subject)), "target": dict(zip(("kind", "name"), target)),
        "value": value, "context": context, "evidence": row["source"], "review_status": "Confirmed"})

U, D, S, A, T = "UseCaseDiagram", "ClassDiagram", "SequenceDiagram", "ActivityDiagram", "StateMachineDiagram"
for number, name in [(1,"ApplyReservation"),(2,"QueryRoom"),(3,"CancelReservation"),(5,"CrossDepartmentApproval")]:
    expectation(number, f"UC-{number}", U, "presence", ("usecase", name))
expectation(5, "UC-APPROVER", U, "actor", ("usecase", "CrossDepartmentApproval"), ("actor", "DepartmentApprover"))
expectation(1, "CLASS-RESERVATION", D, "presence", ("class", "Reservation"))
expectation(10, "CLASS-ROOM-COUNT", D, "multiplicity", ("class", "Reservation"), ("class", "MeetingRoom"), "1")
expectation(10, "CLASS-RESERVATION-COUNT", D, "multiplicity", ("class", "MeetingRoom"), ("class", "Reservation"), "0..*")
expectation(11, "CLASS-STATUS", D, "attribute", ("class", "Reservation"), ("attribute", "status"))
expectation(9, "SEQ-FINAL-CHECK", S, "presence", ("message", "FinalAvailabilityCheck"))
expectation(9, "SEQ-FINAL-ORDER", S, "order", ("message", "FinalAvailabilityCheck"), ("message", "WriteReservation"))
expectation(9, "SEQ-ATOMIC", S, "atomic", ("message", "FinalAvailabilityCheck"), ("message", "WriteReservation"))
expectation(7, "SEQ-REJECT-RELEASE", S, "presence", ("message", "ReleaseRejectedSlot"))
expectation(8, "ACT-CANCEL-RELEASE", A, "presence", ("action", "ReleaseCancelledSlot"))
expectation(8, "ACT-CANCEL-PATH", A, "path", ("action", "CancelReservation"), ("action", "ReleaseCancelledSlot"))
expectation(5, "ACT-REJECT-BRANCH", A, "guard", ("decision", "Approval"), value="rejected")
expectation(8, "STATE-CANCEL", T, "transition", ("state", "Approved"), ("state", "Cancelled"), "CancelReservation")
expectation(7, "STATE-REOPEN", T, "transition", ("state", "Rejected"), ("state", "Available"), "ReleaseRejectedSlot")


def step(ident, action, number, previous=""):
    return {"id": ident, "previous_step": previous, "actor": requirements[number-1]["actor"],
        "action": action, "business_objects": ["Reservation", "TimeSlot"], "to_actor": "System",
        "postconditions": ["时间段重新开放"] if "Release" in action else [],
        "requirement_ids": [f"R{number:03d}"], "evidence": requirements[number-1]["source"]}

ucs = {"id": "UCS-RESERVE", "intent": "会议室预约、审批及取消", "role": "User",
    "preconditions": [], "postconditions": ["预约已登记或明确拒绝"],
    "basic_flow": [step("STEP-APPLY", "ApplyReservation", 1), step("STEP-FINAL", "FinalAvailabilityCheck", 9, "STEP-APPLY"),
                   step("STEP-WRITE", "WriteReservation", 9, "STEP-FINAL")],
    "alternative_flows": [{"id": "FLOW-CANCEL", "condition": "会议开始前取消",
        "steps": [step("STEP-CANCEL", "CancelReservation", 3), step("STEP-RELEASE-CANCEL", "ReleaseCancelledSlot", 8, "STEP-CANCEL")]}],
    "exception_flows": [{"id": "FLOW-REJECT", "condition": "跨部门审批拒绝",
        "steps": [step("STEP-APPROVE", "CrossDepartmentApproval", 5), step("STEP-RELEASE-REJECT", "ReleaseRejectedSlot", 7, "STEP-APPROVE")]}],
    "business_objects": ["Reservation", "MeetingRoom", "TimeSlot"], "requirement_ids": [r["id"] for r in requirements],
    "evidence": [citation(doc, 1, 11)], "review_status": "Confirmed"}
objects = [{"id": "OBJ-RESERVATION", "name": "Reservation", "attributes": ["status"],
    "states": ["Pending", "Approved", "Rejected", "Cancelled"], "methods": ["CancelReservation"],
    "constraints": [], "relationships": [{"target": "MeetingRoom", "relation": "association", "multiplicity": "1", "evidence": [citation(doc, 10)]}],
    "requirement_ids": [r["id"] for r in requirements], "evidence": [citation(doc, 1, 11)], "review_status": "Confirmed"}]
(DEST / "baseline.json").write_text(json.dumps({"requirements": requirements, "business_objects": objects, "use_cases": [ucs]}, ensure_ascii=False, indent=2), encoding='utf-8')

usecase = '''@startuml
actor User
actor DepartmentApprover
usecase ApplyReservation
usecase QueryRoom
usecase CancelReservation
usecase CrossDepartmentApproval
User --> ApplyReservation
User --> QueryRoom
User --> CancelReservation
DepartmentApprover --> CrossDepartmentApproval
@enduml
'''
domain = '''@startuml
class Reservation {
  status : ReservationStatus
}
class MeetingRoom
Reservation "0..*" -- "1" MeetingRoom
@enduml
'''
seq = '''@startuml
actor User
participant System
database Store
User -> System : ApplyReservation
System -> Store : PreliminaryAvailabilityCheck
critical ConfirmReservation
System -> Store : FinalAvailabilityCheck
System -> Store : WriteReservation
end
alt approved
System -> User : ApproveReservation
else rejected
System -> Store : ReleaseRejectedSlot
end
@enduml
'''
act = '''@startuml
|User|
start
:ApplyReservation;
|System|
:FinalAvailabilityCheck;
:WriteReservation;
if (Approval) then (approved)
:ApproveReservation;
else (rejected)
:ReleaseRejectedSlot;
endif
|User|
:CancelReservation;
|System|
:ReleaseCancelledSlot {in:Reservation; out:TimeSlot};
stop
@enduml
'''
state = '''@startuml
state Available
state Pending
state Approved
state Rejected
state Cancelled
[*] --> Available
Available --> Pending : ApplyReservation
Pending --> Approved : CrossDepartmentApproval [approved]
Pending --> Rejected : CrossDepartmentApproval [rejected]
Rejected --> Available : ReleaseRejectedSlot
Approved --> Cancelled : CancelReservation [before meeting]
Cancelled --> Available : ReleaseCancelledSlot
@enduml
'''
for variant in ("good", "bad"):
    directory = DEST / variant
    directory.mkdir(exist_ok=True)
    contents = dict(zip(("usecase.puml", "domain.puml", "sequence.puml", "activity.puml", "state.puml"), (usecase, domain, seq, act, state)))
    if variant == "bad":
        contents["usecase.puml"] = usecase.replace("usecase CrossDepartmentApproval\n", "").replace("DepartmentApprover --> CrossDepartmentApproval\n", "")
        contents["domain.puml"] = domain.replace("  status : ReservationStatus\n", "").replace('"1" MeetingRoom', '"0..*" MeetingRoom')
        contents["sequence.puml"] = seq.replace("System -> Store : FinalAvailabilityCheck\n", "").replace("System -> Store : ReleaseRejectedSlot\n", "")
        contents["activity.puml"] = act.replace(":ReleaseCancelledSlot {in:Reservation; out:TimeSlot};\n", "").replace("else (rejected)\n:ReleaseRejectedSlot;\n", "")
        contents["state.puml"] = state.replace("Approved --> Cancelled : CancelReservation [before meeting]\n", "").replace("Rejected --> Available : ReleaseRejectedSlot\n", "")
    for name, source in contents.items():
        (directory / name).write_text(source, encoding='utf-8')
    manifest = {"name": "会议室预约一致性检查", "requirements": ["../requirements.md"], "baseline": "../baseline.json",
        "models": [{"path": filename, "model_type": mt, "scope_complete": True} for filename, mt in zip(contents, (U,D,S,A,T))],
        "config": {"top_k": 4, "threshold": .1, "closed_vocabulary": True}}
    (directory / "case.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')

labels = {"planted_defects": ["UC-5", "CLASS-ROOM-COUNT", "CLASS-STATUS", "SEQ-FINAL-CHECK", "SEQ-REJECT-RELEASE", "ACT-CANCEL-RELEASE", "ACT-REJECT-BRANCH", "STATE-CANCEL", "STATE-REOPEN"]}
(DEST / "expected-labels.json").write_text(json.dumps(labels, indent=2), encoding='utf-8')
print("Built explicit fixtures in", DEST)
