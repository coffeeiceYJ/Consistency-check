'use strict';
const obligationKindLabels={action:'业务动作',precondition:'前置条件',postcondition:'后置结果',condition:'触发条件',business_object:'业务对象上下文',attribute:'属性',multiplicity:'关联数量',ordering:'执行顺序',atomicity:'原子操作',state_transition:'状态变化',constraint:'业务约束',capability:'用户可见功能',interaction:'交互行为',process_step:'业务流程步骤',decision_branch:'决策分支',class_presence:'显式类定义'};
const applicabilityLabels={Applicable:'适用','Not Applicable':'不适用',Uncertain:'范围或职责待确认'};
function obligationCoverageTable(rows){
 const table=el('table'),head=el('tr');for(const title of ['需求','图类型','已满足 / 应检查','汇总结果'])head.append(el('th',title));table.append(head);
 for(const row of rows){const tr=el('tr');for(const value of [row.requirement_id,modelLabels[row.model_type],row.satisfied+' / '+row.total,resultLabels[row.result]||applicabilityLabels[row.result]||row.result])tr.append(el('td',value));table.append(tr)}return table;
}
function renderObligationAnalysis(data){
 const obligations=data.obligations||[],projections=data.obligation_applicabilities||[],verdicts=new Map((data.obligation_results||[]).map(r=>[r.projection_id,r]));
 const coverage=data.requirement_assessments||[];
 $('obligationSummary').textContent=obligations.length?`已拆解 ${obligations.length} 项义务，按各类图的表达职责分别检查。每项保留需求来源、触发条件与后置结果。`:'当前尚无细粒度检查记录，执行新版检查后可在这里查看。';
 const select=$('obligationRequirementFilter'),previous=select.value;select.replaceChildren(new Option('全部需求',''));
 for(const r of data.requirements)if(obligations.some(o=>o.requirement_id===r.id))select.append(new Option(r.id+'　'+r.text.slice(0,45),r.id));select.value=previous;
 select.onchange=()=>renderObligationAnalysis(data);$('obligationList').replaceChildren();
 if(data.model_scopes?.length){
  const details=el('details',undefined,'card');details.append(el('summary','按文件查看识别出的业务范围'));
  for(const scope of data.model_scopes){
   const name=data.models.find(m=>m.id===scope.model_id)?.name||modelLabels[scope.model_type];
   details.append(el('h3',name),el('p',scope.summary));
   if(scope.boundaries.length)details.append(el('p',scope.boundaries.join(' · '),'muted small'));
   renderEvidence(details,scope.evidence.slice(0,4));
  }
  $('obligationList').append(details);
 }
 for(const o of obligations.filter(o=>!select.value||o.requirement_id===select.value)){
  const section=el('details',undefined,'card');section.append(el('summary',o.requirement_id+' · '+(obligationKindLabels[o.kind]||o.kind)+' · '+o.text));
  if(o.condition)section.append(el('p','条件　'+o.condition));if(o.trigger)section.append(el('p','触发动作　'+o.trigger));
  for(const p of projections.filter(p=>p.obligation_id===o.id)){
   const result=verdicts.get(p.id),line=el('p');line.append(el('b',modelLabels[p.model_type]+'　'),el('span',applicabilityLabels[p.applicability]+' · '+p.responsibility));
   if(result)line.append(el('span',' · '+(resultLabels[result.result]||applicabilityLabels[result.result]||result.result)));section.append(line);
   if(p.model_scopes?.length)for(const scope of p.model_scopes){
    const name=data.models.find(m=>m.id===scope.model_id)?.name||scope.model_id;
    const label={Required:'必须表达',Optional:'可选表达',Outside:'范围外',Unknown:'范围待确认',Covered:'已由确认约束覆盖'}[scope.scope];
    section.append(el('p',name+' · '+label+'　'+scope.reason,'muted small'));
   }
  }
  renderEvidence(section,o.evidence);jsonDetails(section,'义务、职责及候选映射详情',{obligation:o,projections:projections.filter(p=>p.obligation_id===o.id),mappings:(data.obligation_mappings||[]).filter(l=>l.obligation_id===o.id)});$('obligationList').append(section);
 }
 $('userCoverageSummary').replaceChildren();
 if(coverage.length){const details=el('details',undefined,'coverage-summary');details.append(el('summary','按需求查看逐项义务覆盖'),el('p','汇总为一致需要该需求在当前图中应表达的各项义务全部满足。部分动作已找到时，未验证的条件和结果仍会保留。','muted small'),obligationCoverageTable(coverage));$('userCoverageSummary').append(details)}
}
