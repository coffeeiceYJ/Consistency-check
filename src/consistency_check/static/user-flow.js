/* User upload -> explicit source review -> live check. Never substitutes fixtures. */
'use strict';
let queuedModels=[],selectedRequirements=new Set(),reviewSignature='',userView='auto';
let userFlowRunning=false,methodInitialized=false;
const ruleNames={presence:'应包含',attribute:'属性',relation:'关系',multiplicity:'多重性',order:'执行先后',path:'流程路径',transition:'状态转换',guard:'分支条件',actor:'参与者',objects:'业务对象',atomic:'原子操作',constraint:'业务约束',forbidden:'禁止出现'};
const sleepForJob=ms=>new Promise(resolve=>setTimeout(resolve,ms));

function modelTypeSelect(value=''){
 const select=el('select');select.append(new Option('请选择图类型',''));
 for(const type of types)select.append(new Option(modelLabels[type],type));select.value=value;return select;
}
function guessModelType(name,text){
 if(name.toLowerCase().endsWith('.json')){
  try{const type=JSON.parse(text).model_type;return types.includes(type)?type:''}catch{return ''}
 }
 const markers={
  UseCaseDiagram:/^\s*(?:usecase\s+|\([^)]*\)\s+as\s+)/im,
  ClassDiagram:/^\s*(?:(?:abstract\s+)?class|enum|interface|datatype)\s+/im,
  SequenceDiagram:/^\s*(?:participant|boundary|control|database|collections|queue|autonumber|alt|critical)\b/im,
  ActivityDiagram:/^\s*(?:start\s*$|\|[^|]+\||:[^;]+;\s*$|if\s*\()/im,
  StateMachineDiagram:/^\s*(?:state\s+|\[\*\]\s*[-.]+>)/im,
 };
 const matches=types.filter(type=>markers[type]?.test(text));
 return matches.length===1?matches[0]:'';
}
function renderQueuedModels(){
 const list=$('userModelFilesList');list.replaceChildren();
 queuedModels.forEach((model,index)=>{
  const row=el('div',undefined,'queued-file'),name=el('span',model.name,'file-name'),select=modelTypeSelect(model.model_type);
  select.setAttribute('aria-label',model.name+' 的模型类型');select.onchange=()=>{model.model_type=select.value};
  const remove=button('移除',()=>{queuedModels.splice(index,1);renderQueuedModels()});remove.dataset.mutate='true';
  row.append(name,select,remove);list.append(row);
 });setBusy(pending);
}
function updateRequirementFiles(){
 $('userRequirementFilesList').replaceChildren();for(const file of $('userRequirementFiles').files)$('userRequirementFilesList').append(el('div',file.name,'requirement-file'));
}
function updateReviewSelection(){
 const count=state.requirements.filter(r=>selectedRequirements.has(r.id)).length;
 $('reviewSelectionCount').textContent=`已选择 ${count} / ${state.requirements.length} 条需求`;
 $('selectAllRequirements').checked=count>0&&count===state.requirements.length;
 $('selectAllRequirements').indeterminate=count>0&&count<state.requirements.length;
 const checkReady=capabilities.llm_configured&&($('userRetrievalMode').value==='lexical'||capabilities.embedding_configured);
 for(const id of ['saveUserReview','confirmUserCheck'])$(id).dataset.unavailable=String(!count||(id==='confirmUserCheck'&&!checkReady));
 setBusy(pending);
}
function readableExpectation(expectation){
 const subject=expectation.subject.name,target=expectation.target.name;
 return [modelLabels[expectation.model_type],ruleNames[expectation.rule]||expectation.rule,subject,target?'→ '+target:'',expectation.value?'；取值：'+expectation.value:'',expectation.context?'；条件：'+expectation.context:''].filter(Boolean).join(' ');
}
function renderRequirementReview(data){
 const signature=JSON.stringify(data.requirements);
 if(signature===reviewSignature){updateReviewSelection();return}
 reviewSignature=signature;
 selectedRequirements=new Set(data.requirements.filter(r=>r.review_status==='Confirmed').map(r=>r.id));
 $('userReviewList').replaceChildren();
 for(const requirement of data.requirements){
  const row=el('article',undefined,'review-requirement'),heading=el('label',undefined,'review-heading'),check=el('input');check.type='checkbox';check.checked=selectedRequirements.has(requirement.id);check.dataset.requirementId=requirement.id;
  check.onchange=()=>{check.checked?selectedRequirements.add(requirement.id):selectedRequirements.delete(requirement.id);updateReviewSelection()};
  heading.append(check,el('span',requirement.id+'　'+requirement.text));row.append(heading);
  const columns=el('div',undefined,'review-columns'),original=el('div',undefined,'review-source'),structured=el('div',undefined,'review-extracted');
  original.append(el('b','需求原文'));for(const ref of requirement.source){const document=data.documents.find(d=>d.id===ref.document_id);original.append(el('small',(document?.name||'需求文档')+` · 第 ${ref.start_line}–${ref.end_line} 行`),el('blockquote',ref.quote))}
  structured.append(el('b','抽取内容'));
  for(const [label,value] of [['参与者',requirement.actor],['行为',requirement.action],['涉及对象',requirement.business_objects.join('、')],['前置条件',requirement.preconditions.join('；')],['后置条件',requirement.postconditions.join('；')],['触发条件',requirement.conditions.join('；')],['约束',requirement.constraints.join('；')]])if(value)structured.append(el('p',label+'：'+value));
  columns.append(original,structured);row.append(columns);
  const constraints=el('div',undefined,'review-constraints');constraints.append(el('b','检查时采用的约束'));
  if(requirement.expectations.length){const items=el('ul');for(const expectation of requirement.expectations)items.append(el('li',readableExpectation(expectation)));constraints.append(items)}else constraints.append(el('p','没有抽取到可执行约束；检查时将保留证据不足的判断。','muted small'));
  row.append(constraints);
  const details=el('details'),summary=el('summary','抽取有误？修改需求');details.append(summary);
  const text=el('textarea');text.className='plain-text';text.value=requirement.text;text.setAttribute('aria-label',requirement.id+' 需求描述');
  details.append(el('p','这里只修改需求描述。结构化字段和检查约束需在“需求管理”中一并核对；修改后需重新确认。','muted small'),text,button('保存描述修改',()=>action('edit_requirement',{item:{...requirement,text:text.value}})),button('打开需求管理',()=>showTab('requirements')));row.append(details);$('userReviewList').append(row);
 }
 updateReviewSelection();
}
function renderUserResults(data){
 const run=data.runs.at(-1);if(!run)return;
 const items=resultRows(data),legacy=(run.analysis_version||0)<3;
 $('userResultTitle').textContent=data.checks_stale?'文件或需求已修改，请重新检查':run.status==='completed'?'本次检查已完成':'本次检查部分完成';
 $('userResultMode').textContent=(run.mode==='live'?(run.retrieval_mode==='lexical'?'LLM 判断 · 本地候选检索':'LLM 判断 · 语义向量检索'):'离线规则检查')+' · '+new Date(run.time).toLocaleString('zh-CN')+' · '+data.models.length+' 份模型';
 $('userResultStats').replaceChildren();for(const [filter,label] of Object.entries(outcomeLabels)){const tile=el('div',undefined,'result-tile');tile.append(el('b',String(items.filter(i=>matchesResultFilter(i,filter)).length)),el('span',legacy&&filter==='issues'?'旧版问题记录':label));tile.dataset.result={issues:'Conflict',review:'Uncertain',coverage:'Uncertain',verified:'Consistent'}[filter];tile.tabIndex=0;tile.setAttribute('role','button');const open=()=>openResultsView({filter});tile.onclick=open;tile.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open()}};$('userResultStats').append(tile)}
 $('userResultNote').textContent=(legacy?'当前显示旧版检查结果。重新检查后将采用业务范围判定和缺陷归并。 ':'')+`共 ${data.issues.length} 条原始检查记录。可在每项结果中展开支持记录和原文证据。`+(run.status!=='completed'?' 部分检查未完成，详情见追踪与覆盖信息。':'');
 if(run.deferred_full_reviews)$('userResultNote').textContent+=` ${run.deferred_full_reviews} 项达到自动复核调用预算，已记录在覆盖信息。`;
}
function renderUserFlow(data){
 if(!methodInitialized){$('userRetrievalMode').value=capabilities.embedding_configured?'semantic':'lexical';methodInitialized=true}
 $('userRetrievalMode').querySelector('[value="semantic"]').disabled=!capabilities.embedding_configured;
 const ready=capabilities.llm_configured&&($('userRetrievalMode').value==='lexical'||capabilities.embedding_configured),hasInputs=data.requirements.length>0&&data.models.length>0,hasRun=data.runs.length>0;
 $('serviceMessage').textContent=capabilities.live_configured?'检查服务已就绪。上传需求与模型后即可开始。':capabilities.llm_configured?'LLM 服务已连接，可使用“本地候选检索 + LLM 判断”进行检查。语义向量检索尚未配置。':'请点击右上角“配置 API 服务”，选择已充值的平台并填写对应密钥。已有需求与模型会保留。';
 $('serviceMessage').classList.toggle('ready',!!ready);
 const lastStage=data.audit.filter(event=>event.event==='llm_stage'||event.event==='provider_configured').at(-1);
 if(capabilities.llm_configured&&lastStage?.status==='failed'&&lastStage.http_status===402){$('serviceMessage').textContent='最近一次 API 请求返回 HTTP 402：当前平台账户余额不足。请核对充值平台和账户，或点击“配置 API 服务”切换至已充值的平台。';$('serviceMessage').classList.remove('ready');$('providerBadge').textContent='API 账户余额不足';$('providerBadge').classList.remove('ready')}
 const lastConnection=data.audit.filter(event=>event.event==='provider_connection_failed'||event.event==='provider_configured').at(-1);
 if(lastConnection?.event==='provider_connection_failed'&&lastConnection.provider==='siliconflow'&&lastConnection.http_status===401){$('serviceMessage').textContent='硅基流动连接验证返回 HTTP 401：密钥无效或已失效。请点击“配置 API 服务”，填入硅基流动控制台中的有效密钥后重新验证。已上传数据会保留。';$('serviceMessage').classList.remove('ready');$('providerBadge').textContent='硅基流动密钥需要更新';$('providerBadge').classList.remove('ready')}
 $('reuseRequirementsLabel').hidden=!data.requirements.length;
 $('reuseRequirementsLabel').lastChild.textContent=`使用当前已经解析的 ${data.requirements.length} 条需求`;
 $('startUserCheck').dataset.unavailable=String(!capabilities.llm_configured);
 const step=userView==='input'?0:userView==='review'?1:hasRun?2:hasInputs?1:0;
 $('userSteps').querySelectorAll('li').forEach((li,index)=>{li.classList.toggle('current',index===step);li.classList.toggle('complete',index<step)});
 $('inputPanel').hidden=step!==0;$('reviewPanel').hidden=step!==1;$('userResultPanel').hidden=step!==2;
 $('currentCheck').replaceChildren();
 if(data.requirements.length){const note=el('span',`当前已保存：${data.requirements.length} 条需求 · ${data.models.length} 份模型`);$('currentCheck').append(note);if(userView==='input'&&hasInputs){const back=button('返回当前检查',()=>{userView='auto';renderUserFlow(state)});back.dataset.navigation='true';$('currentCheck').append(back)}}
 const warnings=data.models.filter(m=>!m.complete);
 $('modelParseSummary').replaceChildren(el('p',`已解析 ${data.models.length} 份模型：`+data.models.map(m=>modelLabels[m.model_type]+'（'+m.name+'）').join('、'),'muted small'));
 if(warnings.length){const warning=el('div',undefined,'parse-warning');warning.append(el('b',warnings.length+' 份模型存在解析诊断，检查结论可能不完整。'));for(const model of warnings)for(const diagnostic of model.diagnostics)warning.append(el('p',`${model.name} 第 ${diagnostic.line} 行：${diagnostic.message}`));$('modelParseSummary').append(warning)}
 renderRequirementReview(data);renderUserResults(data);
 $('reviewServiceHint').textContent=ready?'勾选表示您已核对需求及其检查约束。未勾选的需求将暂不参与本次检查。':'所选检查方式尚未配置。您可以先保存需求确认，或选择当前可用的检查方式。';
 updateReviewSelection();
}
function renderJobProgress(job){
 if(job.status!=='running'||!job.progress)return;
 const names={obligations:'拆解细粒度检查义务',model_scope:'识别每份模型的业务范围',obligation_mapping:'按义务关联模型元素',obligation_check:'逐项核查义务与结构证据',obligation_absence:'复核完整模型范围',applicability:'判断模型适用性',mapping:'关联需求与模型',check_UseCaseDiagram:'检查用例图',check_ClassDiagram:'检查领域类图',check_SequenceDiagram:'检查顺序图',check_ActivityDiagram:'检查活动图',check_StateMachineDiagram:'检查状态机图'};
 const progress=(names[job.progress.stage]||'执行检查')+' · API 调用 '+job.progress.calls+' 次';
 $('userProgress').hidden=false;$('userProgress').replaceChildren(el('span',undefined,'progress-spinner'),el('div',progress));notice(progress,'running');
}
async function requestUserAction(actionName,data,label){
 $('userProgress').hidden=false;$('userProgress').replaceChildren(el('span',undefined,'progress-spinner'),el('div',label));notice(label,'running');
 await submitAction(actionName,data);
 let job;do{await sleepForJob(700);job=await getJSON('/api/job');renderJobProgress(job)}while(job.status==='running');
 await refresh();if(job.status!=='completed')throw Error(job.error||'操作未完成');return job;
}
async function userTask(fn){
 if(pending)throw Error('当前操作尚未完成，请稍候');userFlowRunning=true;setBusy(true);
 try{await fn();notice('操作完成')}finally{userFlowRunning=false;$('userProgress').hidden=true;setBusy(false);renderUserFlow(state)}
}
async function startUserCheck(){
 const reuse=$('reuseRequirements').checked,documents=[];
 if(!reuse){for(const file of $('userRequirementFiles').files)documents.push({name:file.name,text:await file.text()});const text=$('userRequirementText').value.trim();if(text)documents.push({name:'粘贴需求.txt',text})}
 if(!reuse&&!documents.length)throw Error('请上传需求文档或粘贴需求原文');
 if(reuse&&([...$('userRequirementFiles').files].length||$('userRequirementText').value.trim()))throw Error('请取消“使用当前需求”，或清空新选择的需求文档');
 if(!queuedModels.length)throw Error('请上传至少一份 UML 模型，或粘贴模型后点击“添加这份模型”');
 if(queuedModels.some(m=>!m.model_type))throw Error('请为每份 UML 文件选择图类型');
 if(!capabilities.llm_configured)throw Error('需求解析服务尚未配置');
 const models=queuedModels.map(m=>({...m,scope_complete:$('userScopeComplete').checked}));
 await userTask(async()=>{await requestUserAction('prepare_check',{documents,models,reuse_requirements:reuse},reuse?'正在解析模型…':'正在解析模型并调用 LLM 抽取需求，请稍候…');userView='review';reviewSignature='';showTab('workspace');renderUserFlow(state);$('reviewPanel').scrollIntoView({block:'start',behavior:'smooth'})});
}
async function confirmUserReview(check){
 const ids=state.requirements.filter(r=>selectedRequirements.has(r.id)).map(r=>r.id);if(!ids.length)throw Error('请勾选已核对的需求');
 const retrieval_mode=$('userRetrievalMode').value;
 if(check&&(!capabilities.llm_configured||(retrieval_mode==='semantic'&&!capabilities.embedding_configured)))throw Error('所选检查方式尚未配置');
 await userTask(async()=>{
  await requestUserAction('confirm_requirements',{ids},'正在保存您确认的需求…');
  if(check){await requestUserAction('check',{retrieval_mode},'正在调用 LLM 检查需求与模型的一致性，请勿重复提交…');userView='auto'}else{userView='review';notice('需求确认已保存')}
 });
}
const pasteType=modelTypeSelect();$('pasteModelType').replaceChildren(...pasteType.children);
$('userRequirementFiles').onchange=updateRequirementFiles;
$('userModelFiles').onchange=()=>guard(async()=>{for(const file of $('userModelFiles').files){const text=await file.text();queuedModels.push({name:file.name,text,model_type:guessModelType(file.name,text)})}$('userModelFiles').value='';renderQueuedModels()});
$('addPastedModel').onclick=()=>guard(()=>{const text=$('userModelText').value.trim(),model_type=$('pasteModelType').value;if(!text||!model_type)throw Error('请填写模型内容并选择图类型');queuedModels.push({name:'粘贴模型-'+(queuedModels.length+1)+(text.startsWith('{')?'.json':'.puml'),text,model_type});$('userModelText').value='';renderQueuedModels()});
$('startUserCheck').onclick=()=>guard(startUserCheck);$('saveUserReview').onclick=()=>guard(()=>confirmUserReview(false));$('confirmUserCheck').onclick=()=>guard(()=>confirmUserReview(true));
$('selectAllRequirements').onchange=()=>{selectedRequirements=$('selectAllRequirements').checked?new Set(state.requirements.map(r=>r.id)):new Set();$('userReviewList').querySelectorAll('[data-requirement-id]').forEach(input=>{input.checked=selectedRequirements.has(input.dataset.requirementId)});updateReviewSelection()};
for(const id of ['changeUserInputs','newUserCheck'])$(id).onclick=()=>{userView='input';renderUserFlow(state);showTab('workspace');window.scrollTo({top:0,behavior:'smooth'})};
$('viewUserResults').onclick=()=>openResultsView({filter:'issues'});
$('viewUserModels').onclick=()=>showTab('models');$('exportUserReport').onclick=()=>guard(()=>action('export'));
$('userRetrievalMode').onchange=()=>renderUserFlow(state);
function setProviderPreset(){
 const siliconflow=$('providerChoice').value==='siliconflow';
 $('providerEndpoint').value=siliconflow?'https://api.siliconflow.cn/v1/chat/completions':'https://api.deepseek.com/chat/completions';
 $('providerModel').value=siliconflow?'deepseek-ai/DeepSeek-V4-Flash':'deepseek-flash';
 $('providerEmbedding').disabled=!siliconflow;$('providerEmbedding').checked=siliconflow;
 $('providerEmbeddingModel').disabled=!siliconflow;$('providerEmbeddingModel').value=siliconflow?'BAAI/bge-m3':'';
}
$('providerChoice').onchange=setProviderPreset;
$('openProviderConfig').onclick=()=>guard(()=>{if(pending)throw Error('请等待当前操作完成');$('providerConfigMessage').textContent='';$('providerApiKey').value='';if(providerInfo.provider==='siliconflow'){$('providerChoice').value='siliconflow';setProviderPreset();$('providerModel').value=providerInfo.model||$('providerModel').value;$('providerEmbeddingModel').value=providerInfo.embedding_model||$('providerEmbeddingModel').value}$('providerConfigDialog').showModal()});
$('closeProviderConfig').onclick=()=>{$('providerApiKey').value='';$('providerConfigDialog').close()};
$('providerConfigDialog').oncancel=()=>{$('providerApiKey').value=''};
$('providerConfigForm').onsubmit=event=>{event.preventDefault();guard(async()=>{
 const data={provider:$('providerChoice').value,model:$('providerModel').value.trim(),api_key:$('providerApiKey').value,embedding:$('providerEmbedding').checked,embedding_model:$('providerEmbeddingModel').value.trim()};
 $('providerApiKey').value='';$('providerConfigMessage').textContent='正在验证连接，请稍候…';
 try{await userTask(async()=>{await requestUserAction('configure_provider',data,'正在验证 API 与所选检索服务…');$('userRetrievalMode').value=capabilities.embedding_configured?'semantic':'lexical';methodInitialized=true;$('providerConfigDialog').close()});notice('API 服务已切换为'+(data.provider==='siliconflow'?'硅基流动':'DeepSeek 官方')+'，可以继续检查')}
 catch(error){$('providerConfigMessage').textContent=userFriendlyError(error.message);throw error}
 finally{data.api_key=''}
 })};
