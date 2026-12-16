/* Local SVG/DOM views. Source text is always inserted as textContent. */
'use strict';
const modelLabels={UseCaseDiagram:'用例图',ClassDiagram:'领域类图',SequenceDiagram:'顺序图',ActivityDiagram:'活动图',StateMachineDiagram:'状态机图'};
const resultLabels={Consistent:'一致',Missing:'遗漏',Conflict:'冲突',Unsupported:'无需求依据',Uncertain:'待核查'};
const resultColors={Consistent:'#359d83',Missing:'#e29860',Conflict:'#ce644e',Unsupported:'#a080b0',Uncertain:'#b0bfcc'};
const resultOrder=Object.keys(resultLabels);
const problemResults=new Set(['Missing','Conflict','Unsupported']);
const outcomeLabels={issues:'一致性缺陷',review:'待人工核查',coverage:'追踪与覆盖信息',verified:'已通过的检查'};
function resultRows(data){
  return data.result_summary?.items||data.issues.map(issue=>({...issue,record_ids:[issue.issue_id],
    channel:problemResults.has(issue.result)?'defect':issue.result==='Consistent'?'verified':
      issue.check_rule==='Reverse Traceability'||issue.check_rule==='Parser Completeness'?'coverage':issue.report_channel||'review'}));
}
function matchesResultFilter(row,filter){
  if(filter==='issues')return row.channel==='defect';
  if(filter in outcomeLabels)return row.channel===filter;
  return !filter||row.result===filter;
}
const ruleLabels={U1:'功能覆盖',U2:'参与者一致性',U3:'业务对象一致性',U4:'用例关系',U5:'设计依据',D1:'业务类覆盖',D2:'属性一致性',D3:'关联关系',D4:'多重性',D5:'业务约束',D6:'设计依据',S1:'交互覆盖',S2:'消息职责',S3:'消息顺序',S4:'分支与循环条件',S5:'原子操作',S6:'交互结果',S7:'设计依据',A1:'活动覆盖',A2:'活动语义',A3:'流程顺序',A4:'控制流与对象流',A5:'分支与异常路径',A6:'设计依据',T1:'状态覆盖',T2:'状态转换',T3:'事件与守卫条件',T4:'状态一致性',T5:'生命周期',T6:'非法状态转换'};
function readableRule(rule){return ruleLabels[rule.split(' ')[0]]||({'Parser Completeness':'模型解析完整性'}[rule])||rule.replace(/^Obligation · /,'检查义务 · ')}
function userFriendlyError(message){const stages={requirements:'需求抽取',objects:'业务对象提取',ucs:'用例规约生成',scenario_review:'测试场景审查',applicability:'模型适用性判断',mapping:'需求与模型关联'};return String(message).replace(/^Stage (\w+) failed after (\d+) attempts: /,(_,stage,count)=>(stages[stage]||stage)+'失败（尝试 '+count+' 次）：')}
let selectedGraphElement=null;

function showTab(id){
  const chosen=tabs.find(t=>t[0]===id)||tabs[0];
  document.querySelectorAll('main>section').forEach(s=>s.classList.toggle('active',s.id===chosen[0]));
  $('nav').querySelectorAll('[data-tab]').forEach(b=>{b.classList.toggle('active',b.dataset.tab===chosen[0]);if(b.classList.contains('active')&&b.parentElement.tagName==='DETAILS')b.parentElement.open=true});
  $('pageTitle').textContent=chosen[1];
  if(location.hash!=='#'+chosen[0])history.replaceState(null,'','#'+chosen[0]);
}

function openResultsView({filter='', modelType='', search=''}={}){
  $('resultFilter').value=filter;
  $('typeFilter').value=modelType;
  $('issueSearch').value=search;
  renderIssues();
  showTab('results');
  const list=$('issueList');
  list.focus({preventScroll:true});
  list.scrollIntoView({block:'start',behavior:'instant'});
}

function openIssue(issue){
  openResultsView({filter:issue.result,modelType:issue.model_type,search:issue.issue_id});
}

function renderDashboard(data){
  $('projectName').textContent=data.name;$('projectName').title=data.name;$('versionLabel').textContent='工作区版本 v'+data.version;
  $('datasetLabel').textContent=data.demo_case==='bad'?'当前：会议室预约 · 缺陷示例':data.demo_case==='good'?'当前：会议室预约 · 正例':'当前：'+data.name;
  const confirmed=data.requirements.filter(r=>r.review_status==='Confirmed').length;
  const items=resultRows(data),problems=items.filter(i=>i.channel==='defect');
  const cards=[['正式需求',confirmed,`${data.requirements.length} 条结构化需求`,'已确认'],
    ['UML 模型',data.models.length,`${new Set(data.models.map(m=>m.model_type)).size} 种模型视图`,'已导入'],
    ['一致性缺陷',problems.length,'按可独立修复的问题统计','需核对'],
    ['待人工核查',items.filter(i=>i.channel==='review').length,'存在具体问题且复核后仍有歧义','人工判断']];
  $('stats').replaceChildren();for(const [label,value,sub,accent] of cards){const c=el('div',undefined,'stat');c.append(el('div',label,'stat-label'),el('div',String(value),'stat-value'),el('div',sub,'stat-sub'),el('span',accent,'stat-accent'));$('stats').append(c)}
  $('modelChart').replaceChildren();const maxCount=Math.max(1,...Object.keys(modelLabels).map(mt=>items.filter(i=>i.model_type===mt).length));
  for(const [mt,label] of Object.entries(modelLabels)){
    const records=items.filter(i=>i.model_type===mt),row=el('div',undefined,'chart-row');row.append(el('span',label,'chart-label'));
    const bar=button('',()=>{$('typeFilter').value=mt;$('resultFilter').value='';$('issueSearch').value='';renderIssues();showTab('results')});bar.className='chart-bar';bar.dataset.navigation='true';bar.setAttribute('aria-label',label+'：'+records.length+' 条检查记录');
    for(const result of resultOrder){const count=records.filter(i=>i.result===result).length;if(!count)continue;const part=el('span');part.style.background=resultColors[result];part.style.width=(count/maxCount*100)+'%';part.title=resultLabels[result]+' '+count;bar.append(part)}
    row.append(bar,el('span',String(records.length),'chart-total'));$('modelChart').append(row)
  }
  $('chartLegend').replaceChildren();for(const result of resultOrder){const label=el('span');const dot=el('i');dot.style.background=resultColors[result];label.append(dot,document.createTextNode(resultLabels[result]));$('chartLegend').append(label)}
  const counts=resultOrder.map(r=>items.filter(i=>i.result===r).length),total=items.length;
  const wrap=el('div',undefined,'donut-wrap'),donut=el('div',undefined,'donut');let progress=0;const gradient=[];
  counts.forEach((count,index)=>{if(!count)return;const start=progress;progress+=count/total*100;gradient.push(`${resultColors[resultOrder[index]]} ${start}% ${progress}%`)});
  donut.style.background=gradient.length?'conic-gradient('+gradient.join(',')+')':'#e9eff3';donut.setAttribute('role','img');donut.setAttribute('aria-label',resultOrder.map((r,i)=>resultLabels[r]+counts[i]).join('，'));
  const hole=el('div',undefined,'donut-hole');hole.append(el('b',String(total)),el('span','检查记录'));donut.append(hole);
  const legend=el('div',undefined,'donut-legend');resultOrder.forEach((result,index)=>{const row=el('div'),name=el('span'),dot=el('i');dot.style.background=resultColors[result];name.append(dot,document.createTextNode(resultLabels[result]));row.append(name,el('b',String(counts[index])));legend.append(row)});
  wrap.append(donut,legend);$('resultChart').replaceChildren(wrap);
  const run=data.runs.at(-1);$('runSummary').textContent=run?`最近运行：${new Date(run.time).toLocaleString('zh-CN')} · ${run.mode==='offline-deterministic'?'离线规则检查':'在线语义检查'} · ${run.status==='completed'?'流程完成':'部分未完成'}`:'尚未运行检查。点击上方示例开始测试。';
  $('freshness').textContent=data.checks_stale?'结果需要更新':'结果对应当前版本';
  const steps=[['确认需求',confirmed>0,`${confirmed} 条已确认`],['准备 UCS',data.use_cases.length>0&&!data.artifacts_stale,`${data.use_cases.length} 份规约`],['解析模型',data.models.length>0,`${data.models.length} 份模型`],['候选映射',data.retrievals.length>0&&!data.checks_stale,`${data.mappings.length} 条候选关联`],['专项检查',data.runs.length>0&&!data.checks_stale,`${total} 条结果`]];
  $('pipeline').replaceChildren();for(const [label,done,description] of steps){const step=el('div',undefined,'pipeline-item'+(done?' done':''));step.append(el('b',label),el('span',description));$('pipeline').append(step)}
  empty($('recentIssues'),problems);for(const issue of problems.slice(0,4)){const row=el('div',undefined,'compact-issue');row.tabIndex=0;row.setAttribute('role','button');const label=el('span',resultLabels[issue.result],'tag '+issue.result);row.append(label,el('div',issue.reasoning,'compact-title'),el('small',(modelLabels[issue.model_type]||issue.model_type)+' · '+(issue.requirement_id||'结构检查')));row.onclick=()=>openIssue(issue);row.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openIssue(issue)}};$('recentIssues').append(row)}
  if(!problems.length&&data.runs.length)$('recentIssues').replaceChildren(el('div','当前没有确定的遗漏、冲突或无依据记录。待核查项仍需核对。','empty'));
}

function renderCapabilities(){
  $('providerBadge').textContent=capabilities.live_configured?'检查服务就绪':capabilities.llm_configured?'LLM 已连接 · 本地候选检索可用':'在线服务未配置';$('providerBadge').classList.toggle('ready',!!capabilities.llm_configured);
  $('liveHint').textContent=capabilities.live_configured?'在线检查会使用已配置的 LLM 与 Embedding 服务。':'尚未配置完整 LLM / Embedding。可以直接运行示例或离线检查；自然语言抽取需要 LLM。';
  $('capabilityList').replaceChildren();for(const [label,ready] of [['本地规则与词向量',true],['LLM 服务',capabilities.llm_configured],['Embedding 服务',capabilities.embedding_configured]]){const item=el('div',undefined,'capability-item'+(ready?' ready':''));item.append(el('b',label),el('span',ready?'可用 / 已配置':'尚未配置'));$('capabilityList').append(item)}
  for(const id of ['demoBad','demoGood']){$(id).dataset.unavailable=capabilities.examples_available?'false':'true'}
  for(const id of ['extract','generateArtifacts','compare']){$(id).dataset.unavailable=capabilities.llm_configured?'false':'true'}
  for(const id of ['checkLive','recheck']){$(id).dataset.unavailable=capabilities.live_configured?'false':'true'}
}

function renderEvidence(parent,refs){
  const grid=el('div',undefined,'evidence-grid');
  for(const ref of refs){const doc=state.documents.find(d=>d.id===ref.document_id),box=el('div',undefined,'evidence-box');box.append(el('b',(doc?.kind==='model'?'模型 · ':'需求 · ')+(doc?.name||ref.document_id)+` · L${ref.start_line}–${ref.end_line}`),el('blockquote',ref.quote));grid.append(box)}
  parent.append(grid);
}

function svgElement(tag,attrs={},text){const item=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))item.setAttribute(k,String(v));if(text!==undefined)item.textContent=text;return item}
function shortLabel(text,max=27){return String(text).length>max?String(text).slice(0,max-1)+'…':String(text)}
function selectableSvg(group,element,callback){group.setAttribute('tabindex','0');group.setAttribute('role','button');group.setAttribute('aria-label',element.kind+' '+element.name);group.dataset.elementId=element.id;group.addEventListener('click',()=>callback(element));group.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();callback(element)}});return group}
function createSvg(width,height){const svg=svgElement('svg',{viewBox:`0 0 ${width} ${height}`,width,height,role:'img','aria-label':'模型解析结构预览'});const defs=svgElement('defs');for(const [name,color] of [['normal','#8aa6b3'],['problem','#d47757']]){const marker=svgElement('marker',{id:'arrow-'+name,viewBox:'0 0 10 10',refX:9,refY:5,markerWidth:6,markerHeight:6,orient:'auto-start-reverse'});marker.append(svgElement('path',{d:'M 0 0 L 10 5 L 0 10 z',fill:color}));defs.append(marker)}svg.append(defs);return svg}

function showElement(element){
  selectedGraphElement=element.id;document.querySelectorAll('[data-element-id]').forEach(g=>g.classList.toggle('selected',g.dataset.elementId===element.id));
  const parent=$('selectedElement');parent.replaceChildren(el('span',element.kind,'tag'),el('h3',element.name||element.kind),el('small',element.id));
  const related=state.issues.filter(i=>i.model_element_ids.includes(element.id));
  if(related.length){const row=el('div',undefined,'row');for(const issue of related)row.append(button((resultLabels[issue.result]||issue.result)+' · '+readableRule(issue.check_rule),()=>openIssue(issue)));parent.append(row)}
  renderEvidence(parent,element.evidence);jsonDetails(parent,'完整解析属性',element.properties);
}

function renderSequence(model,problems){
  const lifelines=model.elements.filter(e=>e.kind==='lifeline'),messages=model.elements.filter(e=>e.kind==='message').sort((a,b)=>a.properties.order-b.properties.order);
  const width=Math.max(790,80+lifelines.length*190),height=Math.max(300,140+messages.length*65),svg=createSvg(width,height),positions=new Map();
  lifelines.forEach((e,i)=>{const x=80+i*(width-160)/Math.max(1,lifelines.length-1);positions.set(e.id,x);svg.append(svgElement('line',{x1:x,x2:x,y1:73,y2:height-28,stroke:'#bfd0da','stroke-dasharray':'5 5'}));const g=svgElement('g',{class:'graph-node'});g.append(svgElement('rect',{x:x-67,y:26,width:134,height:45,rx:7,fill:'#fff',stroke:'#9fb9c4'}),svgElement('text',{x,y:54,'text-anchor':'middle',fill:'#244c5b'},shortLabel(e.name,18)));svg.append(selectableSvg(g,e,showElement))});
  messages.forEach((e,i)=>{const source=positions.get(e.properties.source),target=positions.get(e.properties.target);if(source===undefined||target===undefined)return;const y=118+i*65,bad=problems.has(e.id),color=bad?'#d47757':'#7395a6';const g=svgElement('g',{class:'graph-edge'});if(source===target)g.append(svgElement('path',{d:`M ${source} ${y} h 45 v 21 h -43`,fill:'none',stroke:color,'stroke-width':bad?2.5:1.5,'marker-end':`url(#arrow-${bad?'problem':'normal'})`}));else g.append(svgElement('line',{x1:source,y1:y,x2:target,y2:y,stroke:color,'stroke-width':bad?2.5:1.5,'stroke-dasharray':e.properties.message_type==='reply'?'5 4':'','marker-end':`url(#arrow-${bad?'problem':'normal'})`}));
    const label=String(e.properties.order)+'. '+e.name;g.append(svgElement('text',{x:(source+target)/2+(source===target?50:0),y:y-8,'text-anchor':source===target?'start':'middle',fill:bad?'#ac4d2c':'#355d6d'},shortLabel(label,45)));
    const guards=(e.properties.contexts||[]).map(c=>c.guard).filter(Boolean);if(guards.length)g.append(svgElement('text',{x:(source+target)/2,y:y+17,'text-anchor':'middle',fill:'#8a9aa7','font-size':10},shortLabel(guards.join(' / '),50)));
    svg.append(selectableSvg(g,e,showElement))});return svg;
}

function renderGraph(model,problems){
  const kinds={UseCaseDiagram:['actor','usecase'],ClassDiagram:['class','entity','interface','enum','datatype'],ActivityDiagram:['initial','final','action','decision','merge','fork','join','object'],StateMachineDiagram:['state','initial','final']}[model.model_type]||[];
  const nodes=model.elements.filter(e=>kinds.includes(e.kind));if(!nodes.length)return null;
  const nodeIds=new Set(nodes.map(e=>e.id)),edges=model.elements.filter(e=>nodeIds.has(e.properties.source)&&nodeIds.has(e.properties.target));
  const width=880,columns=model.model_type==='ClassDiagram'?3:model.model_type==='UseCaseDiagram'?3:4,cellWidth=(width-60)/columns,rowHeight=model.model_type==='ClassDiagram'?166:132,height=Math.max(310,70+Math.ceil(nodes.length/columns)*rowHeight),svg=createSvg(width,height),positions=new Map();
  nodes.forEach((node,i)=>positions.set(node.id,{x:30+(i%columns)*cellWidth+cellWidth/2,y:57+Math.floor(i/columns)*rowHeight}));
  for(const edge of edges){const a=positions.get(edge.properties.source),b=positions.get(edge.properties.target),bad=problems.has(edge.id),stroke=bad?'#d47757':'#9eb5c0';const g=svgElement('g',{class:'graph-edge'});
    const dx=b.x-a.x,dy=b.y-a.y,dist=Math.hypot(dx,dy)||1,ax=a.x+dx/dist*44,ay=a.y+dy/dist*28,bx=b.x-dx/dist*58,by=b.y-dy/dist*30;
    const path=a.x===b.x&&a.y===b.y?`M ${a.x+72} ${a.y} c 60 -60 60 60 0 12`:`M ${ax} ${ay} L ${bx} ${by}`;
    g.append(svgElement('path',{d:path,fill:'none',stroke,'stroke-width':bad?2.5:1.4,'stroke-dasharray':['include','extend','dependency'].includes(edge.kind)?'5 4':'','marker-end':`url(#arrow-${bad?'problem':'normal'})`}));
    const props=edge.properties;let label=edge.kind==='transition'?[props.event,props.guard?'['+props.guard+']':'',props.effect?'/ '+props.effect:''].filter(Boolean).join(' '):props.guard||(['association','control_flow','object_flow'].includes(edge.kind)?'':edge.kind);
    if(props.ends)label=props.ends.map(end=>end.multiplicity?.raw||'?').join(' — ');
    if(label){const text=svgElement('text',{x:(ax+bx)/2,y:(ay+by)/2-6,'text-anchor':'middle',fill:'#778d99','font-size':11,style:'paint-order:stroke;stroke:#fafcfd;stroke-width:5px;stroke-linejoin:round'},shortLabel(label,26));g.append(text)}
    svg.append(selectableSvg(g,edge,showElement));
  }
  for(const node of nodes){const p=positions.get(node.id),members=model.elements.filter(e=>e.properties.owner===node.id&&['attribute','operation'].includes(e.kind)),bad=problems.has(node.id)||members.some(m=>problems.has(m.id)),stroke=bad?'#d47757':'#9cb8c5',fill=bad?'#fff1e9':'#ffffff',g=svgElement('g',{class:'graph-node'});
    if(node.kind==='initial'||node.kind==='final'){g.append(svgElement('circle',{cx:p.x,cy:p.y,r:node.kind==='initial'?10:14,fill:node.kind==='initial'?'#446674':'#fafcfd',stroke:'#446674','stroke-width':2}));if(node.kind==='final')g.append(svgElement('circle',{cx:p.x,cy:p.y,r:8,fill:'#446674'}))}
    else if(node.kind==='decision'||node.kind==='merge'){g.append(svgElement('polygon',{points:`${p.x},${p.y-33} ${p.x+64},${p.y} ${p.x},${p.y+33} ${p.x-64},${p.y}`,fill,stroke,'stroke-width':1.5}),svgElement('text',{x:p.x,y:p.y+4,'text-anchor':'middle',fill:'#365b69','font-size':11},shortLabel(node.name,18)))}
    else if(node.kind==='fork'||node.kind==='join'){g.append(svgElement('rect',{x:p.x-62,y:p.y-4,width:124,height:8,rx:3,fill:'#486e7d'}))}
    else if(node.kind==='usecase'){g.append(svgElement('ellipse',{cx:p.x,cy:p.y,rx:92,ry:31,fill,stroke,'stroke-width':1.5}),svgElement('text',{x:p.x,y:p.y+4,'text-anchor':'middle',fill:'#2a5263','font-size':12},shortLabel(node.name,25)))}
    else{const isClass=model.model_type==='ClassDiagram',h=isClass?90:57;g.append(svgElement('rect',{x:p.x-90,y:p.y-28,width:180,height:h,rx:isClass?5:9,fill,stroke,'stroke-width':1.5}),svgElement('text',{x:p.x,y:p.y-5,'text-anchor':'middle',fill:'#244e60','font-size':12},shortLabel(node.name,25)));
      if(isClass){g.append(svgElement('line',{x1:p.x-90,y1:p.y+7,x2:p.x+90,y2:p.y+7,stroke:'#dbe5ea'}));members.slice(0,2).forEach((m,i)=>g.append(svgElement('text',{x:p.x-78,y:p.y+26+i*18,fill:'#607e8d','font-size':11},shortLabel(m.name+(m.properties.type?' : '+m.properties.type:''),27))))}
      else g.append(svgElement('text',{x:p.x,y:p.y+15,'text-anchor':'middle',fill:'#8ba0ac','font-size':10},node.properties.swimlane||node.kind));
    }svg.append(selectableSvg(g,node,showElement));
  }return svg;
}

function renderModelGraph(model,data){
  const canvas=$('modelGraph');$('selectedElement').replaceChildren();selectedGraphElement=null;
  if(!model){canvas.replaceChildren(el('div','尚未导入模型。可先运行示例，或在上方上传文件。','empty'));$('graphSummary').textContent='导入模型后，查看节点和关系。';$('modelSource').value='';return}
  const related=data.issues.filter(i=>i.model_type===model.model_type&&problemResults.has(i.result));
  const problems=new Set(related.flatMap(i=>i.model_element_ids));
  const svg=model.model_type==='SequenceDiagram'?renderSequence(model,problems):renderGraph(model,problems);
  canvas.replaceChildren(svg||el('div','当前模型没有可预览的节点，请检查解析诊断。','empty'));
  $('graphSummary').textContent=`${model.name} · ${model.elements.length} 个元素 · ${model.complete?'解析完整':model.diagnostics.length+' 条解析诊断'} · ${related.length} 条同类型问题记录`;
  $('modelSource').value=data.documents.find(d=>d.id===model.id)?.text||'';
  if(model.diagnostics.length){const box=el('div',undefined,'evidence-box');box.append(el('b','解析诊断'));for(const d of model.diagnostics)box.append(el('p',`L${d.line} · ${d.message}`));$('selectedElement').append(box)}
}

function syncGraphModels(){const previous=$('graphModel').value;$('graphModel').replaceChildren();for(const model of state.models){const option=el('option',(modelLabels[model.model_type]||model.model_type)+' · '+model.name);option.value=model.id;$('graphModel').append(option)}if(state.models.some(m=>m.id===previous))$('graphModel').value=previous;renderModelGraph(state.models.find(m=>m.id===$('graphModel').value),state)}
function locateIssue(issue){const model=state.models.find(m=>m.elements.some(e=>issue.model_element_ids.includes(e.id)))||state.models.find(m=>m.model_type===issue.model_type);if(!model)return;$('graphModel').value=model.id;renderModelGraph(model,state);const e=model.elements.find(e=>e.id===issue.model_element_id);if(e)showElement(e);else{$('selectedElement').append(el('h3',resultLabels[issue.result]+' · '+readableRule(issue.check_rule)),el('p',issue.reasoning));renderEvidence($('selectedElement'),issue.evidence)}showTab('models');$('modelGraph').scrollIntoView({block:'center'})}
