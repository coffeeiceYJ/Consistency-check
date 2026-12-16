"""CLI for imports, review, checks, feedback, export and local workbench."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from .contracts import ContractError, MODEL_TYPES
from .providers import configured_runner, configured_embedder
from .requirements import (read_document, extract, build_artifacts, review_requirement,
    review_candidate, edit_requirement, edit_object, edit_ucs, analyze_candidate_relations)
from .mapping import review_mapping, review_applicability, Normalizer
from .report import export_report, review_issue, create_feedback, resolve_feedback
from .store import ProjectStore, new_state, log, invalidate
from .uml import import_model
from .workflow import load_manifest, run_checks
from .vendor.model_client import ModelError


def parser():
    p = argparse.ArgumentParser(description="需求与五类 UML 一致性检查（模块 5 不实现）")
    sub = p.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="从清单或空项目创建工作目录")
    init.add_argument("project")
    init.add_argument("--manifest")
    init.add_argument("--offline", action="store_true")
    ingest = sub.add_parser("extract", help="通过 LLM 导入自然语言需求")
    ingest.add_argument("project"); ingest.add_argument("documents", nargs='+')
    for name in ("show", "artifacts", "compare-candidates"):
        item = sub.add_parser(name); item.add_argument("project")
    model = sub.add_parser("import-model")
    model.add_argument("project"); model.add_argument("path")
    model.add_argument("--type", required=True, choices=MODEL_TYPES)
    model.add_argument("--scope-complete", action="store_true")
    model.add_argument("--id"); model.add_argument("--requirement", action="append", default=[])
    check = sub.add_parser("check")
    check.add_argument("project"); check.add_argument("--offline", action="store_true")
    check.add_argument("--affected-only", action="store_true"); check.add_argument("--output")
    review = sub.add_parser("review")
    review.add_argument("project")
    review.add_argument("kind", choices=["requirement", "candidate", "mapping", "applicability", "issue"])
    review.add_argument("id"); review.add_argument("status")
    review.add_argument("--element"); review.add_argument("--model-type", choices=MODEL_TYPES)
    review.add_argument("--obligation", help="Obligation ID for an obligation-level mapping review")
    review.add_argument("--structured"); review.add_argument("--acknowledge-conflicts", action="store_true")
    edit = sub.add_parser("edit")
    edit.add_argument("project"); edit.add_argument("kind", choices=["requirement", "object", "ucs", "synonyms", "config"])
    edit.add_argument("json_file", nargs='?'); edit.add_argument("--delete")
    feedback = sub.add_parser("feedback")
    feedback.add_argument("project"); feedback.add_argument("issue_id")
    resolve = sub.add_parser("resolve-feedback")
    resolve.add_argument("project"); resolve.add_argument("feedback_id")
    resolve.add_argument("resolution", choices=["RequirementGap", "ModelGap", "Uncertain"])
    resolve.add_argument("answer"); resolve.add_argument("--use-case"); resolve.add_argument("--scenario")
    export = sub.add_parser("export")
    export.add_argument("project"); export.add_argument("output")
    demo = sub.add_parser("demo", help="离线运行人工确认的会议室测试输入，非 LLM 效果验证")
    demo.add_argument("--case", choices=["good", "bad"], default="bad")
    demo.add_argument("--output", required=True)
    serve = sub.add_parser("serve", help="本地浏览器工作台")
    serve.add_argument("project"); serve.add_argument("--port", type=int, default=8765)
    return p


def validate_config(value):
    if not isinstance(value, dict) or set(value) - {"top_k", "threshold", "closed_vocabulary", "baseline_complete"}:
        raise ContractError("Config supports top_k, threshold, closed_vocabulary and baseline_complete only")
    import math
    if "top_k" in value and (type(value["top_k"]) is not int or not 1 <= value["top_k"] <= 100):
        raise ContractError("top_k must be 1–100")
    if "threshold" in value and (type(value["threshold"]) not in (int, float) or not math.isfinite(value["threshold"]) or not -1 <= value["threshold"] <= 1):
        raise ContractError("threshold must be -1 to 1")
    if "closed_vocabulary" in value and type(value["closed_vocabulary"]) is not bool:
        raise ContractError("closed_vocabulary must be boolean")
    if "baseline_complete" in value and type(value["baseline_complete"]) is not bool:
        raise ContractError("baseline_complete must be boolean")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "demo":
            examples = Path(__file__).resolve().parents[2] / "examples" / "meeting-room"
            if not examples.exists():
                raise ContractError("Demo data is in the source distribution; run this command from the project source")
            state = load_manifest(examples / args.case / "case.json")
            run_checks(state, configured_embedder(True))
            export_report(state, args.output)
            print(json.dumps({"mode": "offline-deterministic", "results": dict(Counter(i['result'] for i in state['issues'])), "output": str(Path(args.output).resolve())}, ensure_ascii=False))
            return 0
        store = ProjectStore(args.project)
        if args.command == "init":
            audit = []
            needs_extraction = args.manifest and not json.loads(Path(args.manifest).read_text(encoding='utf-8-sig')).get("baseline")
            runner = configured_runner(audit) if needs_extraction and not args.offline else None
            state = load_manifest(args.manifest, runner) if args.manifest else new_state()
            state["audit"].extend(audit)
            store.save(state, expected_version=0)
            print("已创建项目：" + str(store.directory))
            return 0
        state = store.load()
        if args.command == "serve":
            from .web import serve
            serve(store, args.port)
            return 0
        if args.command == "show":
            print(json.dumps(state, ensure_ascii=False, indent=2))
            return 0
        if args.command == "extract":
            extract(state, [read_document(p) for p in args.documents], configured_runner(state["audit"]))
        elif args.command == "artifacts":
            build_artifacts(state, configured_runner(state["audit"]))
        elif args.command == "compare-candidates":
            analyze_candidate_relations(state, configured_runner(state["audit"]))
        elif args.command == "import-model":
            import_model(state, read_document(args.path, "model", args.id), args.type, args.scope_complete, args.requirement)
        elif args.command == "check":
            runner = None if args.offline else configured_runner(state["audit"])
            run_checks(state, configured_embedder(args.offline), runner, args.affected_only)
        elif args.command == "review":
            if args.kind == "requirement":
                review_requirement(state, args.id, args.status)
            elif args.kind == "candidate":
                structured = json.loads(Path(args.structured).read_text(encoding='utf-8-sig')) if args.structured else None
                runner = configured_runner(state["audit"]) if args.status == "Confirmed" and structured is None else None
                review_candidate(state, args.id, args.status, runner, structured, args.acknowledge_conflicts)
            elif args.kind == "mapping":
                review_mapping(state, args.id, args.element, args.status, obligation_id=args.obligation)
            elif args.kind == "applicability":
                review_applicability(state, args.id, args.model_type, args.status)
            else:
                review_issue(state, args.id, args.status)
        elif args.command == "edit":
            value = json.loads(Path(args.json_file).read_text(encoding='utf-8-sig')) if args.json_file else None
            if args.kind == "requirement":
                edit_requirement(state, value)
            elif args.kind == "object":
                edit_object(state, value, args.delete)
            elif args.kind == "ucs":
                edit_ucs(state, value, value.get("review_status") == "Confirmed")
            elif args.kind == "synonyms":
                Normalizer(value)
                state["synonyms"] = value
                invalidate(state)
                log(state, "synonyms_edited")
            else:
                validate_config(value)
                state["config"].update(value)
                invalidate(state)
                log(state, "config_edited")
        elif args.command == "feedback":
            print(json.dumps(create_feedback(state, args.issue_id), ensure_ascii=False))
        elif args.command == "resolve-feedback":
            resolve_feedback(state, args.feedback_id, args.resolution, args.answer, args.use_case, args.scenario)
        elif args.command == "export":
            export_report(state, args.output)
            print(str(Path(args.output).resolve()))
            return 0
        store.save(state)
        if args.command == "check":
            if args.output:
                export_report(state, args.output)
            print(json.dumps(dict(Counter(i['result'] for i in state['issues'])), ensure_ascii=False))
        else:
            print("已保存版本 " + str(state["version"]))
        return 0
    except (ContractError, ValueError, OSError, KeyError, TypeError, ModelError) as exc:
        if 'state' in locals() and 'store' in locals() and args.command not in ('init', 'show', 'serve', 'demo'):
            try:
                clean = store.load()
                fresh = [a for a in state["audit"] if a not in clean["audit"]]
                clean["audit"].extend(a for a in fresh if a.get("event") in ("llm_stage", "pipeline_failed"))
                log(clean, "cli_operation_failed", command=args.command, kind=type(exc).__name__)
                store.save(clean)
            except (OSError, ContractError, ValueError):
                pass
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
