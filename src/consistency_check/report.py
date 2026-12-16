"""Human feedback, reviewable issues and JSON/CSV/HTML/Markdown exports."""
import csv
import html
import json
from pathlib import Path

from .contracts import ContractError, REVIEW, sid, utc_now, verify_sources
from .findings import summarize_results
from .store import log, invalidate


def review_issue(state, issue_id, status):
    if status not in REVIEW:
        raise ContractError("Invalid review status")
    row = next((i for i in state["issues"] if i["issue_id"] == issue_id), None)
    if not row:
        raise ContractError("Unknown issue")
    row["review_status"] = status
    log(state, "issue_review", id=issue_id, status=status)


def create_feedback(state, issue_id, question=None):
    item = next((i for i in state["issues"] if i["issue_id"] == issue_id), None)
    if not item:
        raise ContractError("Unknown issue")
    ident = sid("FEEDBACK-", issue_id)
    existing = next((f for f in state["feedback"] if f["id"] == ident), None)
    if existing:
        return existing
    row = {"id": ident, "issue_id": issue_id, "question": question or "此差异属于需求遗漏还是模型遗漏？请结合引文确认。",
           "evidence": item["evidence"], "resolution": "Pending", "answer": "", "candidate_id": None}
    state["feedback"].append(row)
    log(state, "feedback_created", id=ident)
    return row


def resolve_feedback(state, feedback_id, resolution, answer, use_case_id=None, scenario_id=None):
    if resolution not in ("RequirementGap", "ModelGap", "Uncertain") or not isinstance(answer, str) or not answer.strip():
        raise ContractError("Provide RequirementGap/ModelGap/Uncertain and a nonempty explanation")
    row = next((f for f in state["feedback"] if f["id"] == feedback_id), None)
    if not row:
        raise ContractError("Unknown feedback")
    if row["candidate_id"]:
        raise ContractError("Feedback already created a candidate; review that candidate before replacing the resolution")
    if resolution == "RequirementGap":
        ucs = next((u for u in state["use_cases"] if u["id"] == use_case_id), None)
        scenario = next((s for s in state["scenarios"] if s["id"] == scenario_id), None)
        if not ucs or not scenario or scenario["use_case_id"] != use_case_id or state["artifacts_stale"]:
            raise ContractError("Link requirement feedback to a current UCS and its test scenario")
        if not row["evidence"]:
            raise ContractError("Requirement-gap feedback needs source/model evidence")
        ident = sid("CAND-FEEDBACK-", row["id"])
        state["candidates"].append({"id": ident, "text": answer, "source_use_case": use_case_id,
            "related_test_scenario": scenario_id, "reasoning": "人工反馈：需求可能遗漏，仍需单独确认",
            "evidence": row["evidence"], "confidence": 1., "review_status": "Pending"})
        row["candidate_id"] = ident
    row.update(resolution=resolution, answer=answer)
    log(state, "feedback_resolved", id=feedback_id, resolution=resolution)
    return row


def _cell(text):
    return str(text).replace('|', '\\|').replace('\n', '<br>')


def obligation_markdown(state):
    if not state.get('obligations'):return []
    lines=['','## 细粒度检查义务','','| 义务 ID | 需求 | 类型 | 检查内容 | 条件 | 触发动作 |',
           '|---|---|---|---|---|---|']
    for o in state['obligations']:
        lines.append('| '+' | '.join(_cell(o[k]) for k in ('id','requirement_id','kind','text','condition','trigger'))+' |')
    lines+=['','## 各类模型的义务覆盖','','逐项义务均满足后才汇总为一致。未适用的职责不参与覆盖计数。',
            '','| 需求 | 图类型 | 已满足 / 应检查 | 汇总结果 | 待核查 |','|---|---|---|---|---|']
    for r in state.get('requirement_assessments',[]):
        lines.append('| '+' | '.join(_cell(v) for v in (r['requirement_id'],r['model_type'],
            f"{r['satisfied']} / {r['total']}",r['result'],r['unresolved']))+' |')
    lines+=['','## 义务表达职责与逐项结论','','| 义务 | 图类型 | 适用性 | 表达职责 | 结果 | 理由 |',
            '|---|---|---|---|---|---|']
    verdicts={r['projection_id']:r for r in state.get('obligation_results',[])}
    for p in state.get('obligation_applicabilities',[]):
        v=verdicts.get(p['id'],{})
        lines.append('| '+' | '.join(_cell(x) for x in (p['obligation_id'],p['model_type'],p['applicability'],
            p['responsibility'],v.get('result','未检查'),v.get('reasoning','')))+' |')
    return lines


def obligation_html(state):
    if not state.get('obligations'):return ''
    esc=lambda value:html.escape(str(value))
    content='<h2>细粒度检查义务与覆盖</h2><p>逐项义务均满足后才汇总为一致。各项结果保留独立来源和模型职责。</p>'
    content+='<div class="table-wrap"><table><tr><th>需求</th><th>图类型</th><th>已满足 / 应检查</th><th>汇总结果</th></tr>'
    for r in state.get('requirement_assessments',[]):
        content+='<tr>'+''.join('<td>'+esc(v)+'</td>' for v in (r['requirement_id'],r['model_type'],
            f"{r['satisfied']} / {r['total']}",r['result']))+'</tr>'
    content+='</table></div><details><summary>展开义务、触发条件及图职责</summary>'
    verdicts={r['projection_id']:r for r in state.get('obligation_results',[])}
    for o in state['obligations']:
        content+='<section class="obligation"><h3>'+esc(o['requirement_id']+' · '+o['text'])+'</h3>'
        content+='<p>'+esc(o['kind']+'　条件 '+o['condition']+'　触发动作 '+o['trigger'])+'</p><ul>'
        for p in state.get('obligation_applicabilities',[]):
            if p['obligation_id']!=o['id']:continue
            v=verdicts.get(p['id'],{})
            content+='<li>'+esc(p['model_type']+' · '+p['responsibility']+' · '+p['applicability']+' · '+v.get('result','未检查'))+'</li>'
        content+='</ul></section>'
    return content+'</details>'


def markdown_report(state):
    summary = summarize_results(state)
    counts = summary['counts']
    run = state['runs'][-1] if state['runs'] else {}
    retrieval = {'lexical': '本地词项候选检索（非语义 Embedding）', 'semantic': '语义向量候选检索'}.get(run.get('retrieval_mode'), '未单独记录')
    lines = [f"# {state['name']}：一致性检查报告", "", f"项目版本：{state['version']}。生成时间（UTC）：{utc_now()}。",
        f"检查模式：{state['runs'][-1]['mode'] if state['runs'] else '未执行'}。结果过期：{state['checks_stale']}。UCS/场景过期：{state['artifacts_stale']}。", "",
        f"候选检索方式：{retrieval}。", "",
        "模块 5（CRUD/业务逻辑驱动补全）本次不实现。离线运行不代表真实 LLM 语义效果。单项 Consistent 不证明整个模型正确。", "",
        f"发现 {counts['defect']} 项缺陷 · {counts['review']} 项待核查 · {counts['coverage']} 条追踪与覆盖信息 · {summary['record_count']} 条原始检查记录", "",
        "## 需求基准与审核", "",
        f"已确认需求 {sum(r['review_status']=='Confirmed' for r in state['requirements'])} / {len(state['requirements'])}；候选需求 {len(state['candidates'])}。",
        "", "## 模型解析与范围", "", "| 模型 | 类型 | 解析完整 | 声明范围完整 | 诊断 |", "|---|---|---|---|---|"]
    for m in state["models"]:
        lines.append('| ' + ' | '.join(_cell(x) for x in [m["name"], m["model_type"], m["complete"], m["scope_complete"], '; '.join(f"L{d['line']}: {d['message']}" for d in m["diagnostics"])]) + ' |')
    for scope in state.get('model_scopes', []):
        lines += ['', f"- {scope['model_type']} · {_cell(scope['summary'])}"]
    for channel, title in [('defect','一致性缺陷'), ('review','待人工核查'), ('coverage','追踪与覆盖信息')]:
        lines += ['', '## '+title, '']
        for row in summary['items']:
            if row['channel']==channel:
                lines.append(f"- **{row['model_type']} · {row['requirement_id'] or row['check_rule']}** {_cell(row['reasoning'])} "
                             f"（{', '.join(row['record_ids'])}）")
                if row.get('suggestion'):
                    lines.append(f"  建议修复　{_cell(row['suggestion'])}")
    lines += obligation_markdown(state)
    lines += ["", "## 检查结果", "", "| 问题 ID | 需求 | 模型类型 | 元素 ID | 规则 | 结果 | 理由 | 置信度 | 审核 |", "|---|---|---|---|---|---|---|---|---|"]
    for i in state["issues"]:
        lines.append('| ' + ' | '.join(_cell(x) for x in [i["issue_id"], i["requirement_id"] or "—", i["model_type"],
            ', '.join(i["model_element_ids"]), i["check_rule"], i["result"], i["reasoning"], i["confidence"], i["review_status"]]) + ' |')
    names = {d["id"]: d["name"] for d in state["documents"]}
    lines += ["", "## 原文证据", ""]
    for i in state["issues"]:
        lines += [f"### {i['issue_id']}", ""]
        for ref in i["evidence"]:
            lines += [f"{names.get(ref['document_id'], ref['document_id'])} L{ref['start_line']}–L{ref['end_line']}：", "",
                      *["> " + line for line in ref["quote"].splitlines()], ""]
    lines += ["## 检查运行记录", "", "```json", json.dumps(state["runs"], ensure_ascii=False, indent=2), "```", "",
              "## 待确认反馈", "", "```json", json.dumps(state["feedback"], ensure_ascii=False, indent=2), "```", ""]
    return '\n'.join(lines)


def export_report(state, directory):
    out = Path(directory)
    if out.exists() and any(out.iterdir()):
        raise ContractError("Report directory must be empty; existing exports are never overwritten")
    out.mkdir(parents=True, exist_ok=True)
    for item in state["issues"]:
        verify_sources(item["evidence"], state["documents"])
    for field in ('obligations','obligation_applicabilities','obligation_results','obligation_mappings','model_scopes'):
        for item in state.get(field,[]):verify_sources(item['evidence'],state['documents'])
    summary = summarize_results(state)
    (out / "result.json").write_text(json.dumps({**state,'result_summary':summary}, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    (out / "report.md").write_text(markdown_report(state), encoding="utf-8")
    fields = ["issue_id", "requirement_id", "model_type", "model_id", "model_element_id", "check_rule", "result", "reasoning", "confidence", "review_status", "evidence",
              "obligation_id","projection_id","obligation_kind","obligation_text","responsibility","inventory_exhaustive"]
    with (out / "checks.csv").open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for item in state["issues"]:
            row = {k: json.dumps(item[k], ensure_ascii=False) if k == "evidence" else item.get(k,'') for k in fields}
            # CSV is an export, not executable spreadsheet input.
            row = {k: "'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v for k, v in row.items()}
            writer.writerow(row)
    rows = {k:[] for k in summary['counts']}
    for item in summary['items']:
        refs = ''.join('<pre>' + html.escape(json.dumps(r, ensure_ascii=False, indent=2)) + '</pre>' for r in item["evidence"])
        claim='<p>本项义务　'+html.escape(item['obligation_text'])+'</p>' if item.get('obligation_text') else ''
        suggestion='<p>建议修复　'+html.escape(item['suggestion'])+'</p>' if item.get('suggestion') else ''
        rows[item['channel']].append(f"<article data-result='{html.escape(item['result'])}'><b>{html.escape(item['result'])} · {html.escape(item['check_rule'])}</b>"+claim+
                    f"<p>{html.escape(item['reasoning'])}</p><small>{html.escape(item['issue_id'])} / {html.escape(item['requirement_id'] or '—')}</small>"
                    +suggestion+f"<details><summary>原文、模型证据与支持记录</summary>{html.escape(', '.join(item['record_ids']))}{refs}</details></article>")
    page = """<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>一致性检查报告</title>
<style>body{font:16px system-ui;background:#f4f6fa;max-width:1100px;margin:40px auto;color:#203047}article{background:white;padding:22px;margin:14px 0;border-left:5px solid #71829a;border-radius:8px}article[data-result=Conflict],article[data-result=Missing]{border-color:#d76843}article[data-result=Consistent]{border-color:#31967a}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:12px}small{color:#68758a}.table-wrap{overflow:auto}table{border-collapse:collapse;width:100%;background:white}td,th{padding:10px;border:1px solid #d9e0e8;text-align:left}.obligation{background:white;padding:12px;margin:12px 0}summary{cursor:pointer;padding:12px}</style>"""
    run = state['runs'][-1] if state['runs'] else {}
    retrieval = {'lexical': '本地词项候选检索（非语义 Embedding）', 'semantic': '语义向量候选检索'}.get(run.get('retrieval_mode'), '未单独记录')
    page += '<h1>'+html.escape(state['name'])+'</h1><p>检查模式 '+html.escape(run.get('mode','未执行'))+' · '+retrieval+'</p>'
    page += '<p>运行状态 '+html.escape(run.get('status','未执行'))+' · 结果过期 '+str(state['checks_stale'])+' · UCS/场景需更新 '+str(state['artifacts_stale'])+'</p>'
    if state.get('model_scopes'):
        names = {m['id']:m['name'] for m in state['models']}
        page += '<details><summary>模型业务范围</summary><ul>'
        for scope in state['model_scopes']:
            page += '<li>'+html.escape(names.get(scope['model_id'],scope['model_type'])+' · '+scope['summary'])+'</li>'
        page += '</ul></details>'
    for channel, title in [('defect','一致性缺陷'), ('review','待人工核查'), ('coverage','追踪与覆盖信息'), ('verified','已通过检查')]:
        heading = f"{title} · {summary['counts'][channel]}"
        if channel=='defect':
            page += '<h2>'+heading+'</h2>'+''.join(rows[channel])
        else:
            page += '<details><summary>'+heading+'</summary>'+''.join(rows[channel])+'</details>'
    page += obligation_html(state)
    (out / "report.html").write_text(page + '</html>', encoding='utf-8')
    (out / "audit.jsonl").write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in state["audit"]), encoding='utf-8')
    return out
