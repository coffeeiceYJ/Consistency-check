"""Loopback-only workbench with CSRF protection and serialized background jobs."""
import json
import os
import re
import secrets
import threading
from copy import deepcopy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .contracts import ContractError, MODEL_TYPES
from .findings import summarize_results
from .providers import configured_runner, configured_embedder
from .requirements import (make_document, extract, build_artifacts, review_requirement,
    review_candidate, edit_requirement, edit_object, edit_ucs, analyze_candidate_relations)
from .mapping import review_mapping, review_applicability, Normalizer
from .report import export_report, create_feedback, resolve_feedback, review_issue
from .store import invalidate, log, new_state
from .uml import import_model
from .workflow import run_checks, load_manifest
from .session_config import public_provider, configure_provider


def example_root():
    return Path(__file__).resolve().parents[2] / "examples" / "meeting-room"


def capabilities():
    """Availability only; never return credentials, their values, or lengths."""
    llm = bool(os.environ.get(os.environ.get('LLM_KEY_ENV', 'DEEPSEEK_API_KEY')))
    embedding = bool(os.environ.get('EMBEDDING_ENDPOINT') and os.environ.get('EMBEDDING_MODEL') and
                     os.environ.get(os.environ.get('EMBEDDING_KEY_ENV', 'EMBEDDING_API_KEY')))
    return {"llm_configured": llm, "embedding_configured": embedding,
            "live_configured": llm and embedding,
            "examples_available": all((example_root() / case / 'case.json').is_file() for case in ('good','bad')),
            "offline_available": True}


def dispatch(state, action, data, store=None, progress=None):
    if action == 'configure_provider':
        configure_provider(state, data)
    elif action == 'prepare_check':
        # Validate every input before spending tokens or changing the current check.
        documents, models = data.get('documents', []), data.get('models', [])
        reuse = data.get('reuse_requirements', False)
        if type(reuse) is not bool or not isinstance(documents, list) or not isinstance(models, list):
            raise ContractError('请选择需求文档和 UML 模型文件')
        if not models or len(models) > 30:
            raise ContractError('请上传 1–30 份 UML 模型')
        if reuse and (documents or not state['requirements']):
            raise ContractError('复用当前需求时不要同时上传新需求文档')
        if not reuse and not documents:
            raise ContractError('请上传需求文档或粘贴需求原文')
        docs, model_docs = [], []
        for spec in documents:
            if not isinstance(spec, dict) or not isinstance(spec.get('name'), str) or Path(spec['name']).suffix.lower() not in ('.txt', '.md'):
                raise ContractError('需求文档目前支持 UTF-8 .txt / .md')
            docs.append(make_document(Path(spec['name']).name, spec.get('text')))
        if sum(len(d['text']) for d in docs) > 100_000:
            raise ContractError('需求原文合计不能超过 100000 字符')
        for spec in models:
            if not isinstance(spec, dict) or not isinstance(spec.get('name'), str) or Path(spec['name']).suffix.lower() not in ('.puml', '.plantuml', '.json'):
                raise ContractError('模型目前支持 .puml / .plantuml / 统一模型 .json')
            if spec.get('model_type') not in MODEL_TYPES or type(spec.get('scope_complete', False)) is not bool:
                raise ContractError('请为每份模型选择正确的 UML 类型')
            model_docs.append((make_document(Path(spec['name']).name, spec.get('text'), 'model'), spec))
        all_docs = docs + [d for d, _ in model_docs]
        if len({d['id'] for d in all_docs}) != len(all_docs):
            raise ContractError('同类输入文件不能重名，请重命名后上传')
        working = new_state('文档与模型一致性检查')
        working['version'], working['audit'] = state['version'], deepcopy(state['audit'])
        if reuse:
            working['requirements'] = deepcopy([r for r in state['requirements'] if r['origin']=='Explicit'])
            if not working['requirements']:
                raise ContractError('当前项目没有从需求原文提取的条目，请重新上传需求')
            working['synonyms'] = deepcopy(state['synonyms'])
            working['documents'] = deepcopy([d for d in state['documents'] if d['kind'] == 'requirement'])
        for doc, spec in model_docs:
            import_model(working, doc, spec['model_type'], spec.get('scope_complete', False), [], preflight=True)
        if not reuse:
            extract(working, docs, configured_runner(working['audit']))
        log(working, 'user_check_prepared', requirements=len(working['requirements']), models=len(models), reused_requirements=reuse)
        state.clear(); state.update(working)
    elif action == 'confirm_requirements':
        selected = data.get('ids')
        known = {r['id'] for r in state['requirements']}
        if not isinstance(selected, list) or not selected or any(not isinstance(x, str) for x in selected) or len(set(selected)) != len(selected) or not set(selected) <= known:
            raise ContractError('请至少勾选一条已核对的需求')
        for requirement in list(state['requirements']):
            review_requirement(state, requirement['id'], 'Confirmed' if requirement['id'] in selected else 'Deferred')
        log(state, 'requirements_reviewed_by_user', confirmed=len(selected), deferred=len(known)-len(selected))
    elif action == "load_demo":
        case = data.get('case')
        if case not in ('good', 'bad') or type(data.get('run', True)) is not bool:
            raise ContractError("Select good/bad and a boolean run option")
        path = example_root() / case / 'case.json'
        if not path.is_file():
            raise ContractError("Example data unavailable; run from the source checkout")
        replacement = load_manifest(path)
        replacement['version'] = state['version']
        replacement['audit'] = state['audit'] + replacement['audit']
        replacement['demo_case'] = case
        log(replacement, 'demo_loaded', case=case, previous_version=state['version'])
        if data.get('run', True):
            run_checks(replacement, configured_embedder(True))
        state.clear()
        state.update(replacement)
    elif action == 'restore_version':
        if store is None:
            raise ContractError("History restore requires a project store")
        replacement = store.load_version(data.get('version'))
        replacement['version'] = state['version']
        replacement['audit'] = list(state['audit'])
        log(replacement, 'version_restored', source_version=data['version'])
        state.clear()
        state.update(replacement)
    elif action == "extract":
        if any(Path(d["name"]).suffix.lower() not in (".txt", ".md") for d in data["documents"]):
            raise ContractError("Requirement format must be UTF-8 .txt or .md")
        documents = [make_document(Path(d["name"]).name, d["text"]) for d in data["documents"]]
        extract(state, documents, configured_runner(state["audit"]))
    elif action == "artifacts":
        build_artifacts(state, configured_runner(state["audit"]))
    elif action == "compare_candidates":
        analyze_candidate_relations(state, configured_runner(state["audit"]))
    elif action == "import_model":
        if Path(data["name"]).suffix.lower() not in (".puml", ".plantuml", ".json"):
            raise ContractError("Model format must be .puml, .plantuml or common .json")
        doc = make_document(Path(data["name"]).name, data["text"], "model")
        previous = next((m for m in state['models'] if m['name'] == doc['name']), None)
        requirement_ids = data.get('requirement_ids', previous['requirement_ids'] if previous else [])
        import_model(state, doc, data["model_type"], data.get("scope_complete", False), requirement_ids, preflight=True)
    elif action == "review_requirement":
        review_requirement(state, data["id"], data["status"])
    elif action == "review_candidate":
        runner = configured_runner(state["audit"]) if data["status"] == "Confirmed" else None
        review_candidate(state, data["id"], data["status"], runner=runner,
                         acknowledge_conflicts=data.get("acknowledge_conflicts", False))
    elif action == "edit_requirement":
        edit_requirement(state, data["item"])
    elif action == "edit_object":
        edit_object(state, data.get("item"), data.get("delete_id"))
    elif action == "edit_ucs":
        edit_ucs(state, data["item"], data.get("confirm", False))
    elif action == "review_mapping":
        review_mapping(state, data["requirement_id"], data["element_id"], data["status"],
                       data.get("is_related"), obligation_id=data.get("obligation_id"))
    elif action == "review_applicability":
        review_applicability(state, data["requirement_id"], data["model_type"], data["applicability"])
    elif action == "check":
        offline = data.get("offline", False)
        retrieval_mode = data.get('retrieval_mode', 'semantic')
        if type(offline) is not bool or retrieval_mode not in ('semantic', 'lexical'):
            raise ContractError('请选择有效的检查方式')
        runner = None if offline else configured_runner(state['audit'], cache_directory=store.directory/'provider-cache' if store else None)
        if runner is not None and progress is not None:
            runner.on_progress = progress
        run_checks(state, configured_embedder(offline or retrieval_mode == 'lexical'), runner, data.get("affected_only", False))
        if state['runs']:
            state['runs'][-1]['retrieval_mode'] = 'lexical' if offline else retrieval_mode
        log(state, 'check_retrieval_mode', mode='lexical' if offline else retrieval_mode, llm_enabled=not offline)
    elif action == "config":
        from .cli import validate_config
        validate_config(data["config"])
        Normalizer(data["synonyms"])
        state["config"].update(data["config"])
        state["synonyms"] = data["synonyms"]
        invalidate(state)
        log(state, "settings_edited")
    elif action == "review_issue":
        finding_id = data.get('finding_id')
        if finding_id:
            finding = next((i for i in summarize_results(state)['items'] if i['finding_id']==finding_id), None)
            if not finding or data['id'] not in finding['record_ids'] or finding['channel'] not in ('defect','review'):
                raise ContractError('复核项已变更，请刷新后再确认')
            for ident in finding['record_ids']:
                review_issue(state, ident, data['status'])
        else:
            review_issue(state, data["id"], data["status"])
    elif action == "feedback":
        create_feedback(state, data["id"])
    elif action == "resolve_feedback":
        resolve_feedback(state, data["id"], data["resolution"], data["answer"], data.get("use_case_id"), data.get("scenario_id"))
    else:
        raise ContractError("Unknown workbench action")


def make_server(store, port=8765):
    token = secrets.token_urlsafe(32)
    job = {"status": "idle", "error": None, "action": None}
    job_lock = threading.Lock()

    def progress(value):
        with job_lock:
            job['progress'] = value

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, status, body, content_type="application/json; charset=utf-8"):
            raw = body.encode('utf-8') if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(raw)

        def json(self, status, value):
            self.send(status, json.dumps(value, ensure_ascii=False))

        def host_valid(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

        def origin_valid(self):
            origin = self.headers.get("Origin")
            return origin is None or origin == "http://" + self.headers.get("Host", "")

        def do_GET(self):
            if not self.host_valid():
                self.json(403, {"error": "Invalid host"}); return
            if self.path == "/":
                page = Path(__file__).with_name("static").joinpath("index.html").read_text(encoding='utf-8')
                self.send(200, page.replace("__CSRF_TOKEN__", token), "text/html; charset=utf-8")
            elif self.path == "/api/session":
                if not self.origin_valid() or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                    self.json(403, {"error": "Invalid local origin"}); return
                self.json(200, {"token": token})
            elif self.path == "/api/state":
                state = store.load()
                self.json(200, {**state, 'result_summary': summarize_results(state)})
            elif self.path == '/api/capabilities':
                self.json(200, capabilities())
            elif self.path == '/api/provider':
                self.json(200, public_provider())
            elif self.path == '/api/history':
                self.json(200, {'versions': store.versions()})
            elif self.path in ('/static/workbench.css', '/static/app.js', '/static/visuals.js',
                               '/static/user-flow.js', '/static/obligations.js'):
                asset = Path(__file__).with_name('static') / self.path.rsplit('/', 1)[1]
                content_type = 'text/css' if asset.suffix == '.css' else 'text/javascript'
                self.send(200, asset.read_bytes(), content_type + '; charset=utf-8')
            elif self.path == "/api/job":
                with job_lock:
                    self.json(200, job)
            elif re.fullmatch(r'/reports/\d{8}T\d{12}Z/(report\.(?:html|md)|result\.json|checks\.csv|audit\.jsonl)', self.path):
                path = store.directory / self.path.lstrip('/')
                if not path.is_file():
                    self.json(404, {"error": "No export"}); return
                mime = {".html": "text/html", ".md": "text/markdown", ".json": "application/json", ".csv": "text/csv"}.get(path.suffix, "text/plain")
                self.send(200, path.read_bytes(), mime + "; charset=utf-8")
            else:
                self.json(404, {"error": "Not found"})

        def do_POST(self):
            if not self.host_valid() or not self.origin_valid():
                self.json(403, {"error": "Invalid local origin"}); return
            if self.headers.get("X-CSRF-Token") != token:
                self.json(403, {"code": "stale_session", "error": "本地会话已过期，请刷新页面后重试"}); return
            if self.path != "/api/action":
                self.json(404, {"error": "Not found"}); return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4*1024*1024:
                    raise ContractError("Request must contain 1 byte–4 MiB")
                payload = json.loads(self.rfile.read(length))
                action, data = payload["action"], payload.get("data", {})
                if not isinstance(data, dict):
                    raise ContractError("Action data must be an object")
                with job_lock:
                    if job["status"] == "running":
                        self.json(409, {"error": "已有操作正在运行"}); return
                    state = store.load()
                    # Provider configuration reads the latest snapshot and does not edit its analysis.
                    if action != "configure_provider" and payload.get("version") != state["version"]:
                        self.json(409, {"error": "项目版本已更新，请刷新后操作"}); return
                    job.update(status="running", error=None, action=action, reports=None, progress=None)

                def execute():
                    try:
                        if action == "export":
                            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
                            export_report(state, store.directory / "reports" / stamp)
                            reports = [f"/reports/{stamp}/{name}" for name in ("report.html", "report.md", "result.json", "checks.csv", "audit.jsonl")]
                        else:
                            dispatch(state, action, data, store, progress=progress)
                            store.save(state)
                            reports = None
                        with job_lock:
                            job.update(status="completed", reports=reports)
                    except Exception as exc:
                        # A failed operation never saves half-completed workflow data.
                        # Preserve sanitized failure/audit events in a fresh snapshot.
                        try:
                            clean = store.load()
                            fresh = [a for a in state["audit"] if a not in clean["audit"]]
                            clean["audit"].extend(a for a in fresh if a.get("event") in ("llm_stage", "pipeline_failed", "provider_connection_failed", "llm_batch_split"))
                            log(clean, "workbench_operation_failed", action=action, kind=type(exc).__name__)
                            store.save(clean)
                        except Exception:
                            pass
                        safe = str(exc) if isinstance(exc, (ContractError, ValueError, OSError)) else type(exc).__name__
                        with job_lock:
                            job.update(status="failed", error=safe)
                threading.Thread(target=execute, daemon=True).start()
                self.json(202, {"status": "running"})
            except (ValueError, KeyError, TypeError, ContractError) as exc:
                self.json(400, {"error": str(exc)})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(store, port=8765):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("port must be 1–65535")
    server = make_server(store, port)
    print(f"本地工作台：http://127.0.0.1:{server.server_port} （Ctrl+C 停止）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
