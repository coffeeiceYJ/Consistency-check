
let state=null,pending=false;let capabilities={},historyVersions=[],providerInfo={};
const $=id=>document.getElementById(id);const types=['UseCaseDiagram','ClassDiagram','SequenceDiagram','ActivityDiagram','StateMachineDiagram'];const results=['Consistent','Missing','Conflict','Unsupported','Uncertain'];
function el(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e}
function button(text,fn){const b=el('button',text);b.type='button';b.dataset.mutate='true';b.onclick=()=>guard(fn);return b}
function jsonDetails(parent,label,value,editable=false,save){const d=el('details'),s=el('summary',label);d.append(s);if(editable){const t=el('textarea');t.value=JSON.stringify(value,null,2);d.append(t,button('保存 JSON',()=>save(JSON.parse(t.value))))}else d.append(el('pre',JSON.stringify(value,null,2)));parent.append(d)}
function card(parent,title,status){const c=el('div',undefined,'card');if(status)c.append(el('span',status,'tag '+status));c.append(el('h3',title));parent.append(c);return c}
function empty(parent,rows){parent.replaceChildren();if(!rows.length)parent.append(el('div','暂无内容','empty'))}
function notice(text,kind=''){$('notice').textContent=text;$('notice').className=kind}
function setBusy(value){pending=value;document.querySelectorAll('button[data-job],button[data-mutate]').forEach(b=>{if(!b.dataset.navigation)b.disabled=value||b.dataset.unavailable==='true'})}
async function guard(fn){try{await fn()}catch(e){notice('操作失败：'+userFriendlyError(e.message),'error')}}
async function getJSON(path){const response=await fetch(path);if(!response.ok)throw Error('本地服务返回 '+response.status);return response.json()}
let localSessionToken=token;
async function submitAction(action,data){
 const body=JSON.stringify({version:state.version,action,data});
 const send=()=>fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':localSessionToken},body});
 let response=await send(),receipt=await response.json();
 if(response.status===403&&receipt.code==='stale_session'){
  const session=await getJSON('/api/session');
  localSessionToken=session.token;
  response=await send();
  receipt=await response.json();
 }
 if(!response.ok)throw Error(receipt.error||'请求失败');
 return receipt;
}
async function refresh(){const [current,available,versions,provider]=await Promise.all([getJSON('/api/state'),getJSON('/api/capabilities'),getJSON('/api/history'),getJSON('/api/provider').catch(()=>({}))]);state=current;capabilities=available;historyVersions=versions.versions;providerInfo=provider;render()}
const actionNames={load_demo:'加载并运行示例',restore_version:'恢复历史版本',extract:'结构化需求',artifacts:'生成 UCS 与测试场景',check:'映射与检查',export:'导出报告',import_model:'解析模型'};
async function action(action,data={}){
 if(pending)throw Error('已有操作正在运行，请等待完成');setBusy(true);notice('正在'+(actionNames[action]||'保存审核结果')+'… 在线模型调用可能需要几分钟。','running');
 try{await submitAction(action,data);poll()}
 catch(e){setBusy(false);throw e}
}
async function poll(){
 try{const j=await getJSON('/api/job');if(j.status==='running'){if(typeof renderJobProgress==='function')renderJobProgress(j);setTimeout(poll,600);return}$('userProgress').hidden=true;setBusy(false);await refresh();notice(j.status==='failed'?'操作失败：'+userFriendlyError(j.error):'操作完成 · 工作区版本 v'+state.version,j.status==='failed'?'error':'');
 if(j.action==='load_demo'&&j.status==='completed')showTab('dashboard');
 if(j.reports){for(const id of ['reportLinks','downloadLinks','userReportLinks']){$(id).replaceChildren();j.reports.forEach(path=>{const a=el('a',path.split('/').pop());a.href=path;a.target='_blank';a.rel='noopener';$(id).append(a)})}}
 }catch(e){setBusy(false);notice('无法连接本地服务：'+e.message+'。服务恢复后点击“刷新”。','error')}
}
function renderMappingReviews(data){
 const links=[...(data.obligation_mappings||[]),...data.mappings.filter(link=>!link.obligation_ids?.length)];
 const obligations=new Map((data.obligations||[]).map(obligation=>[obligation.id,obligation]));
 const elements=new Map(data.models.flatMap(model=>model.elements.map(element=>[element.id,element.name])));
 $('mappingCount').textContent=links.length+' 条候选关联';
 empty($('mappingList'),links);
 for(const link of links){
  const obligation=obligations.get(link.obligation_id);
  const title=(obligation?.text||link.requirement_id)+' → '+(elements.get(link.candidate_element_id)||link.candidate_element_id);
  const row=card($('mappingList'),title,link.review_status);
  row.append(el('p',link.reason));
  jsonDetails(row,'证据与关联类型',link);
  const related=el('input'),label=el('label','此元素与本项义务相关');
  related.type='checkbox';related.checked=link.is_related;label.prepend(related);
  row.append(label,button('确认本项关联',()=>action('review_mapping',{
   requirement_id:link.requirement_id,element_id:link.candidate_element_id,
   obligation_id:link.obligation_id,status:'Confirmed',is_related:related.checked
  })));
 }
}
function render(){
 $('notice').textContent='版本 '+state.version+' · '+(state.checks_stale?'检查结果需更新':'检查结果已生成')+' · '+(state.artifacts_stale?'UCS／场景需更新':'UCS／场景已生成');
 renderDashboard(state);renderCapabilities();syncGraphModels();if(typeof renderUserFlow==='function')renderUserFlow(state);
 const previousVersion=$('historyVersion').value;$('historyVersion').replaceChildren();[...historyVersions].reverse().forEach(v=>{const o=el('option','版本 v'+v+(v===state.version?'（当前）':''));o.value=String(v);$('historyVersion').append(o)});if(historyVersions.includes(Number(previousVersion)))$('historyVersion').value=previousVersion;
 empty($('requirementList'),state.requirements);state.requirements.forEach(r=>{const c=card($('requirementList'),r.id+' · '+r.text,r.review_status);jsonDetails(c,'原文、结构字段与检查约束（可编辑）',r,true,item=>action('edit_requirement',{item}));c.append(button('确认需求及约束',()=>action('review_requirement',{id:r.id,status:'Confirmed'})),button('拒绝',()=>action('review_requirement',{id:r.id,status:'Rejected'})),button('待定',()=>action('review_requirement',{id:r.id,status:'Deferred'})))});
 empty($('objectList'),state.business_objects);state.business_objects.forEach(o=>{const c=card($('objectList'),o.name,o.review_status);jsonDetails(c,'查看／编辑对象',o,true,item=>action('edit_object',{item}));c.append(button('确认对象',()=>action('edit_object',{item:{...o,review_status:'Confirmed'}})),button('删除对象',()=>action('edit_object',{delete_id:o.id})))});
 empty($('ucsList'),state.use_cases);state.use_cases.forEach(u=>{const c=card($('ucsList'),u.id+' · '+u.intent,u.review_status);jsonDetails(c,'三类流程、条件与对象',u,true,item=>action('edit_ucs',{item}));c.append(button('确认 UCS',()=>action('edit_ucs',{item:u,confirm:true})))});empty($('scenarioList'),state.scenarios);state.scenarios.forEach(s=>{const c=card($('scenarioList'),s.id,s.flow_type);jsonDetails(c,'测试步骤与预期结果',s)});
 $('candidateRelations').replaceChildren();jsonDetails($('candidateRelations'),'重复／冲突审查结果',state.candidate_relations);empty($('candidateList'),state.candidates);state.candidates.forEach(c=>{const e=card($('candidateList'),c.text,c.review_status);e.append(el('p',c.reasoning));jsonDetails(e,'来源、证据与置信度',c);const ack=el('input');ack.type='checkbox';const l=el('label','我已核对重复／冲突提示');l.prepend(ack);e.append(l,button('确认并加入基准',()=>action('review_candidate',{id:c.id,status:'Confirmed',acknowledge_conflicts:ack.checked})),button('拒绝',()=>action('review_candidate',{id:c.id,status:'Rejected'})),button('待定',()=>action('review_candidate',{id:c.id,status:'Deferred'})))});
 empty($('modelList'),state.models);state.models.forEach(m=>{const c=card($('modelList'),m.name+' · '+m.model_type,m.complete?'已解析':'存在诊断');c.append(el('p',`${m.elements.length} 个元素 · 范围声明完整：${m.scope_complete}`));jsonDetails(c,'解析元素与诊断',m);const doc=state.documents.find(d=>d.id===m.id);if(doc)jsonDetails(c,'PlantUML／JSON 源码',doc.text)});
 $('retrievalList').textContent=JSON.stringify(state.retrievals,null,2);empty($('appList'),state.applicabilities);state.applicabilities.forEach(a=>{const c=card($('appList'),a.requirement_id+' · '+a.model_type,a.review_status);c.append(el('p',a.reason));const s=el('select');['Applicable','Not Applicable','Uncertain'].forEach(v=>{const o=el('option',v);o.value=v;s.append(o)});s.value=a.applicability;c.append(s,button('确认适用性',()=>action('review_applicability',{requirement_id:a.requirement_id,model_type:a.model_type,applicability:s.value})))});
 renderMappingReviews(state);
 if(typeof renderObligationAnalysis==='function')renderObligationAnalysis(state);renderIssues();empty($('feedbackList'),state.feedback);state.feedback.forEach(f=>{const c=card($('feedbackList'),f.question,f.resolution);jsonDetails(c,'反馈证据',f);if(f.resolution==='Pending'){const select=el('select');['RequirementGap','ModelGap','Uncertain'].forEach(v=>{const o=el('option',v);o.value=v;select.append(o)});const answer=el('textarea');answer.placeholder='需求遗漏时写候选需求；其他情况说明判断理由';const u=el('select'),s=el('select');state.use_cases.forEach(x=>{const o=el('option',x.id);o.value=x.id;u.append(o)});state.scenarios.forEach(x=>{const o=el('option',x.id+' / '+x.use_case_id);o.value=x.id;s.append(o)});c.append(select,answer,u,s,button('保存反馈',()=>action('resolve_feedback',{id:f.id,resolution:select.value,answer:answer.value,use_case_id:u.value,scenario_id:s.value})))}});
 $('topK').value=state.config.top_k;$('threshold').value=state.config.threshold;$('closedVocabulary').checked=!!state.config.closed_vocabulary;$('baselineComplete').checked=!!state.config.baseline_complete;$('synonyms').value=JSON.stringify(state.synonyms,null,2);$('auditList').textContent=JSON.stringify({runs:state.runs,audit:state.audit.slice(-100)},null,2);setBusy(pending)
}
function renderIssues(){
 if(!state)return;const filter=$('resultFilter').value,query=$('issueSearch').value.trim().toLowerCase();
 const items=resultRows(state);
 const rows=items.filter(i=>matchesResultFilter(i,filter)&&(!$('typeFilter').value||i.model_type===$('typeFilter').value)&&(!query||[i.finding_id,...i.record_ids,...(i.requirement_ids||[i.requirement_id]),i.check_rule,i.obligation_text||'',i.reasoning,i.model_type,...i.model_element_ids].join(' ').toLowerCase().includes(query)));
 $('issueCount').textContent=`显示 ${rows.length} / ${items.length} 项结果 · ${state.issues.length} 条原始记录`+(state.checks_stale?' · 当前结果需更新':'');empty($('issueList'),rows);
 if(!rows.length)$('issueList').replaceChildren(el('div',!state.runs.length?'尚未运行检查。请到“开始检查”上传需求文档与 UML 模型。':filter==='issues'?'当前筛选下没有确定的问题。可选择“待核查”查看证据不足的项目。':'当前筛选下没有检查记录。','empty'));
 rows.forEach(i=>{const c=card($('issueList'),readableRule(i.check_rule)+' · '+(i.requirement_id||'模型结构 / 设计依据'),i.channel==='coverage'?'覆盖信息':resultLabels[i.result]);c.dataset.result=i.result;const badge=c.querySelector('.tag');if(badge)badge.className='tag '+i.result;const requirement=state.requirements.find(r=>r.id===i.requirement_id);if(requirement)c.append(el('p','需求　'+requirement.text,'result-requirement'));if(i.obligation_text)c.append(el('p','本项义务　'+i.obligation_text,'result-requirement'));c.append(el('p',i.reasoning));
 if(i.suggestion)c.append(el('p','建议修复　'+i.suggestion));
 const meta=el('div',undefined,'issue-meta');meta.append(el('span',modelLabels[i.model_type]||i.model_type),el('span','置信度 '+Math.round(i.confidence*100)+'%'),el('span',i.review_status),el('span',i.issue_id));c.append(meta);
 renderEvidence(c,i.evidence.slice(0,4));jsonDetails(c,`完整证据与 ${i.record_ids.length} 条检查记录`,{finding:i,records:state.issues.filter(r=>i.record_ids.includes(r.issue_id))});const actions=el('div',undefined,'row');const locate=button('查看模型位置',()=>locateIssue(i));locate.dataset.navigation='true';actions.append(locate);
 if(i.channel==='defect'||i.channel==='review')actions.append(button('确认结果',()=>action('review_issue',{id:i.issue_id,finding_id:i.finding_id,status:'Confirmed'})),button('拒绝结果',()=>action('review_issue',{id:i.issue_id,finding_id:i.finding_id,status:'Rejected'})),button('反馈需求 / 模型差异',()=>action('feedback',{id:i.issue_id})));c.append(actions);
 });setBusy(pending)
}
const tabs=[['workspace','开始检查','＋'],['results','检查结果','◎'],['models','模型预览','◇'],['requirements','需求管理','≡'],['artifacts','需求补全与用例规约','▱'],['candidates','补全需求审核','✓'],['mapping','映射审核','⋈'],['dashboard','内置示例与统计','◫'],['settings','设置与历史','⚙']];
const advancedNav=el('details',undefined,'advanced-nav');advancedNav.append(el('summary','高级功能'));$('nav').append(advancedNav);
tabs.forEach(([id,label,icon],index)=>{const b=button('',()=>showTab(id));b.dataset.navigation='true';b.dataset.tab=id;b.append(el('span',icon,'nav-icon'),document.createTextNode(label));if(index<3)$('nav').insertBefore(b,advancedNav);else advancedNav.append(b)});
types.forEach(t=>{for(const id of ['modelType','typeFilter']){const o=el('option',modelLabels[t]);o.value=t;$(id).append(o)}});
for(const [value,label] of Object.entries(outcomeLabels)){
 const option=$('resultFilter').querySelector(`[value="${value}"]`)||new Option(label,value);
 option.textContent=label;if(!option.parentElement)$('resultFilter').append(option);
}
results.forEach(t=>{const o=el('option',resultLabels[t]);o.value=t;$('resultFilter').append(o)});
$('resultFilter').onchange=renderIssues;$('typeFilter').onchange=renderIssues;$('issueSearch').oninput=renderIssues;
$('extract').onclick=()=>guard(async()=>{const docs=await Promise.all([...$('requirementFiles').files].map(async f=>({name:f.name,text:await f.text()})));if(!docs.length)throw Error('请选择需求文件');await action('extract',{documents:docs})});
$('generateArtifacts').onclick=()=>guard(()=>action('artifacts'));$('compare').onclick=()=>guard(()=>action('compare_candidates'));
$('addObject').onclick=()=>guard(()=>action('edit_object',{item:JSON.parse($('newObject').value)}));
$('importModel').onclick=()=>guard(async()=>{const f=$('modelFile').files[0];if(!f)throw Error('请选择模型');await action('import_model',{name:f.name,text:await f.text(),model_type:$('modelType').value,scope_complete:$('scopeComplete').checked})});
$('checkLive').onclick=()=>guard(()=>action('check'));$('checkOffline').onclick=()=>guard(()=>action('check',{offline:true}));$('recheck').onclick=()=>guard(()=>action('check',{affected_only:true}));$('export').onclick=()=>guard(()=>action('export'));
$('saveSettings').onclick=()=>guard(()=>action('config',{config:{top_k:Number($('topK').value),threshold:Number($('threshold').value),closed_vocabulary:$('closedVocabulary').checked,baseline_complete:$('baselineComplete').checked},synonyms:JSON.parse($('synonyms').value)}));
$('demoBad').onclick=()=>guard(()=>action('load_demo',{case:'bad'}));$('demoGood').onclick=()=>guard(()=>action('load_demo',{case:'good'}));
$('runCurrent').onclick=()=>guard(()=>action('check',{offline:true}));$('exportDashboard').onclick=()=>guard(()=>action('export'));
$('openImport').onclick=()=>showTab('models');$('openResults').onclick=()=>openResultsView();$('openProblems').onclick=()=>openResultsView({filter:'issues'});
$('graphModel').onchange=()=>renderModelGraph(state.models.find(m=>m.id===$('graphModel').value),state);
$('saveModelSource').onclick=()=>guard(()=>{const model=state.models.find(m=>m.id===$('graphModel').value);if(!model)throw Error('请先选择模型');return action('import_model',{name:model.name,text:$('modelSource').value,model_type:model.model_type,scope_complete:model.scope_complete})});
$('restoreVersion').onclick=()=>guard(()=>action('restore_version',{version:Number($('historyVersion').value)}));
async function reconnect(){await refresh();const j=await getJSON('/api/job');if(j.status==='running'){setBusy(true);notice('上次操作仍在运行，正在等待完成…','running');poll()}}
$('refresh').onclick=()=>guard(reconnect);window.addEventListener('hashchange',()=>showTab(location.hash.slice(1)));showTab(location.hash.slice(1)||'workspace');guard(reconnect);
