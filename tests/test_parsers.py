import json
import unittest

from helpers import fixture
from consistency_check.requirements import make_document
from consistency_check.uml import parse_model, import_model
from consistency_check.contracts import ContractError, MODEL_TYPES


def parse(text, mt):
    return parse_model(make_document('test.puml',text,'model','TEST'),mt,True)


class ParserTests(unittest.TestCase):
    def test_five_fixtures_complete_unique_and_located(self):
        state=fixture()
        self.assertEqual({m['model_type'] for m in state['models']},set(MODEL_TYPES))
        ids=[]
        for model in state['models']:
            self.assertTrue(model['complete'],model['diagnostics'])
            ids.extend(e['id'] for e in model['elements'])
            self.assertTrue(all(e['evidence'][0]['start_line']>=1 for e in model['elements']))
        self.assertEqual(len(ids),len(set(ids)))

    def test_usecase_include_extend_generalization_direction(self):
        m=parse('@startuml\nactor User\nusecase Book\nusecase Pay\nBook .> Pay : <<include>>\nPay .> Book : <<extend>>\nBook <|-- Pay\n@enduml','UseCaseDiagram')
        self.assertTrue(m['complete'],m['diagnostics'])
        names={e['id']:e['name'] for e in m['elements']}
        incl=next(e for e in m['elements'] if e['kind']=='include')
        self.assertEqual((names[incl['properties']['source']],names[incl['properties']['target']]),('Book','Pay'))
        self.assertEqual({e['kind'] for e in m['elements']}&{'include','extend','generalization'},{'include','extend','generalization'})

    def test_class_members_multiplicity_and_constraint(self):
        m=parse('@startuml\nclass Booking {\n+ status : String\n+ cancel() : void\n}\nclass Room\nBooking "0..*" --> "1" Room\nnote right of Booking : capacity >= 0\n@enduml','ClassDiagram')
        self.assertTrue(m['complete'],m['diagnostics'])
        rel=next(e for e in m['elements'] if e['kind']=='association')
        self.assertEqual(rel['properties']['ends'][1]['multiplicity']['upper'],1)
        self.assertEqual({e['kind'] for e in m['elements']}&{'attribute','operation','constraint'},{'attribute','operation','constraint'})

    def test_sequence_nested_fragments_guards_order_reply_and_sender(self):
        m=parse('@startuml\nparticipant "User" as U\nparticipant S\nalt available\nloop attempts < 3\nU -> S : Confirm\nS --> U : Result\nend\nelse unavailable\nS -> U : Reject\nend\n@enduml','SequenceDiagram')
        self.assertTrue(m['complete'],m['diagnostics'])
        messages=[e for e in m['elements'] if e['kind']=='message']
        self.assertEqual([e['properties']['order'] for e in messages],[1,2,3])
        self.assertEqual(messages[1]['properties']['message_type'],'reply')
        self.assertEqual(len(messages[0]['properties']['contexts']),2)
        self.assertEqual(messages[2]['properties']['contexts'][0]['guard'],'unavailable')

    def test_activity_decision_merge_fork_join_lane_and_data(self):
        text='@startuml\n|User|\nstart\nif (available) then (yes)\n:Book {in:Room; out:Booking};\nelse (no)\n:Reject;\nendif\nfork\n:Notify;\nfork again\n:Audit;\nend fork\nstop\n@enduml'
        m=parse(text,'ActivityDiagram')
        self.assertTrue(m['complete'],m['diagnostics'])
        kinds={e['kind'] for e in m['elements']}
        self.assertTrue({'initial','final','action','control_flow','decision','merge','fork','join','swimlane'}<=kinds)
        book=next(e for e in m['elements'] if e['name']=='Book')
        self.assertEqual(book['properties']['inputs'],['Room'])
        self.assertEqual(book['properties']['outputs'],['Booking'])
        no=next(e for e in m['elements'] if e['kind']=='control_flow' and e['properties']['guard']=='no')
        self.assertIn(no['properties']['target'],{e['id'] for e in m['elements']})

    def test_state_events_guards_effects_and_initial_final(self):
        m=parse('@startuml\nstate "Approved" as A\nstate Cancelled\n[*] --> A\nA --> Cancelled : cancel [before start] / releaseSlot\nCancelled --> [*]\n@enduml','StateMachineDiagram')
        self.assertTrue(m['complete'],m['diagnostics'])
        transition=next(e for e in m['elements'] if e['kind']=='transition' and e['properties']['event']=='cancel')
        self.assertEqual(transition['properties']['guard'],'before start')
        self.assertEqual(transition['properties']['effect'],'releaseSlot')
        self.assertTrue({'initial','final','state','transition'}<={e['kind'] for e in m['elements']})

    def test_unknown_or_unclosed_syntax_always_diagnosed(self):
        for mt in MODEL_TYPES:
            with self.subTest(mt=mt):
                m=parse('@startuml\n!include remote-file\nunsupported syntax\n',mt)
                self.assertFalse(m['complete'])
                self.assertTrue(m['diagnostics'])
        m=parse('@startuml\nA -> B : x\nalt condition\n@enduml','SequenceDiagram')
        self.assertFalse(m['complete'])

    def test_common_json_and_dangling_references(self):
        data={'model_type':'StateMachineDiagram','elements':[
            {'id':'A','kind':'state','name':'Approved','properties':{}},
            {'id':'B','kind':'state','name':'Cancelled','properties':{}},
            {'id':'T','kind':'transition','name':'cancel','properties':{'source':'A','target':'B','event':'cancel','guard':'','effect':''}}]}
        doc=make_document('model.json',json.dumps(data,indent=2),'model','JSON')
        m=parse_model(doc,'StateMachineDiagram')
        self.assertEqual(m['elements'][2]['properties']['source'],'JSON:A')
        data['elements'][2]['properties']['target']='missing'
        with self.assertRaises(ContractError):
            parse_model(make_document('model.json',json.dumps(data),'model'),'StateMachineDiagram')

    def test_model_replacement_invalidates_both_old_and_new_types(self):
        state=fixture();state['dirty_model_types']=[]
        doc=make_document('replacement.puml','@startuml\nA -> B : action\n@enduml','model','MODEL-1')
        import_model(state,doc,'SequenceDiagram')
        self.assertEqual(set(state['dirty_model_types']),{'UseCaseDiagram','SequenceDiagram'})

    def test_same_filename_reupload_uses_existing_manifest_id(self):
        state=fixture();count=len(state['models'])
        old=state['models'][0];source=next(d for d in state['documents'] if d['id']==old['id'])
        doc=make_document(source['name'],source['text'],'model')
        replaced=import_model(state,doc,'UseCaseDiagram',True)
        self.assertEqual(len(state['models']),count)
        self.assertEqual(replaced['id'],old['id'])

    def test_json_invalid_property_types_rejected(self):
        raw={'model_type':'ClassDiagram','elements':[{'id':'attr','kind':'attribute','name':'status','properties':{}}]}
        with self.assertRaises(ContractError):
            parse_model(make_document('invalid.json',json.dumps(raw),'model'),'ClassDiagram')
        raw={'model_type':'SequenceDiagram','elements':[
            {'id':'a','kind':'lifeline','name':'a','properties':{}},
            {'id':'m','kind':'message','name':'m','properties':{'source':'a','target':'a','order':'1'}}]}
        with self.assertRaises(ContractError):
            parse_model(make_document('invalid.json',json.dumps(raw),'model'),'SequenceDiagram')
