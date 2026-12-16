import unittest
from copy import deepcopy

from helpers import fixture, QueueClient
from consistency_check.contracts import ContractError
from consistency_check.obligations import build_obligations, project_obligations
from consistency_check.structural_mapping import structural_context, retrieve_projections, map_obligations, judge_obligation_pairs
from consistency_check.providers import LexicalEmbedder, StageRunner
from consistency_check.mapping import review_mapping


class StructuralMappingTests(unittest.TestCase):
    def setup_case(self):
        s=fixture('bad');build_obligations(s)
        model=next(m for m in s['models'] if m['model_type']=='ActivityDiagram')
        projections=project_obligations(s['obligations'],['ActivityDiagram'])
        return s,model,[p for p in projections if p['applicability']!='Not Applicable']

    def test_context_includes_incident_flows_endpoints_and_respects_bound(self):
        s,m,_=self.setup_case();e=next(e for e in m['elements'] if e['name']=='CancelReservation')
        context=structural_context(m,[e['id']],limit=8)
        self.assertTrue(any(x['kind']=='control_flow' for x in context['elements']))
        self.assertTrue(all(x['context_only'] for x in context['elements'] if x['id']!=e['id']))
        self.assertLessEqual(len(structural_context(m,[e['id']],limit=2)['elements']),2)
        self.assertTrue(structural_context(m,[e['id']],limit=2)['truncated'])

    def test_projection_retrieval_filters_kinds_threshold_and_keeps_real_top_k(self):
        s,m,ps=self.setup_case();ps=ps[:3]
        rows=retrieve_projections(ps,s['obligations'],m,LexicalEmbedder(),k=2,threshold=-1)
        self.assertEqual(len(rows),len(ps));index={e['id']:e for e in m['elements']}
        for p,row in zip(ps,rows):
            self.assertLessEqual(len(row['candidates']),2)
            for c in row['candidates']:
                self.assertIn(index[c['element_id']]['kind'],p['element_kinds'])
                self.assertIn('structural_score',c);self.assertIn('similarity',c)
        with self.assertRaises(ContractError):retrieve_projections(ps,s['obligations'],m,LexicalEmbedder(),k=0)

    def test_context_neighbor_cannot_be_promoted_to_a_selected_mapping(self):
        s,m,ps=self.setup_case();p=ps[0]
        rows=retrieve_projections([p],s['obligations'],m,LexicalEmbedder(),k=1,threshold=-1)
        c=rows[0]['candidates'][0]
        other=next(e['id'] for e in m['elements'] if e['id']!=c['element_id'])
        response={'links':[{'projection_id':p['id'],'candidate_element_id':other,'is_related':True,
            'relation_type':'supports','reason':'invented selection','confidence':.9}]}
        with self.assertRaises(ContractError):
            judge_obligation_pairs(rows,s['obligations'],m,s['documents'],StageRunner(QueueClient(response),retries=0))

    def test_mapping_records_obligation_id_and_structural_context_without_mutating_review(self):
        s,m,ps=self.setup_case();s['models']=[m];s['config']['threshold']=-1;before=deepcopy(s['requirements'])
        map_obligations(s,LexicalEmbedder())
        self.assertTrue(s['obligation_mappings']);self.assertTrue(s['obligation_applicabilities'])
        self.assertTrue(all(l['obligation_id'] and l['projection_id'] for l in s['obligation_mappings']))
        self.assertEqual(s['requirements'],before)
        self.assertEqual(len(s['mappings']),len({(l['requirement_id'],l['model_id'],l['candidate_element_id']) for l in s['mappings']}))

    def test_review_and_rerun_do_not_propagate_to_another_obligation(self):
        s,m,_=self.setup_case()
        s['models']=[m]
        s['config'].update(threshold=-1,top_k=100)
        original=next(o for o in s['obligations'] if o['kind']=='action' and not o['expectation'])
        second={**deepcopy(original),'id':'ANOTHER-OBLIGATION','text':'Different action'}
        s['obligations']=[original,second]
        map_obligations(s,LexicalEmbedder())
        element_id=next(l['candidate_element_id'] for l in s['obligation_mappings'] if l['obligation_id']==second['id'] and not l['is_related'])
        before=deepcopy(next(l for l in s['obligation_mappings'] if l['obligation_id']==second['id'] and l['candidate_element_id']==element_id))
        with self.assertRaises(ContractError):
            review_mapping(s,original['requirement_id'],element_id,'Confirmed',True)
        review_mapping(s,original['requirement_id'],element_id,'Confirmed',True,obligation_id=original['id'])
        for rerun in (False,True):
            if rerun:map_obligations(s,LexicalEmbedder())
            links={l['obligation_id']:l for l in s['obligation_mappings'] if l['candidate_element_id']==element_id}
            self.assertEqual(links[second['id']],before)
            self.assertTrue(links[original['id']]['is_related'])
            self.assertEqual(links[original['id']]['review_status'],'Confirmed')
