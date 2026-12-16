"""Load source documents and verify literal citations, independent of model clients."""
from pathlib import Path
import hashlib
import json


class ContractError(ValueError):
    pass


def document(path, document_id, kind):
    path = Path(path).resolve()
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise ContractError(f"Empty input: {path.name}")
    return {"id": document_id, "kind": kind, "file": str(path), "text": text,
            "lines": text.splitlines(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def load_case(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("requirements"), list) or not data["requirements"]:
        raise ContractError("requirements must be a nonempty list of .txt/.md paths")
    if not isinstance(data.get("models"), list) or not data["models"]:
        raise ContractError("models must be a nonempty list of .puml paths")
    docs = []
    for kind, key, prefix, suffixes in [("requirement", "requirements", "R", {".txt", ".md"}),
                                          ("model", "models", "D", {".puml"})]:
        for i, name in enumerate(data[key], 1):
            if not isinstance(name, str) or Path(name).suffix.lower() not in suffixes:
                raise ContractError(f"Unsupported {kind} input")
            docs.append(document(path.parent / name, f"{prefix}{i}", kind))
    if len({x["file"] for x in docs}) != len(docs):
        raise ContractError("Duplicate input document")
    if type(data.get("scope_complete", False)) is not bool:
        raise ContractError("scope_complete must be boolean")
    if not isinstance(data.get("scope", ""), str):
        raise ContractError("scope must be text")
    if sum(len(x["text"]) for x in docs) > 100_000:
        raise ContractError("Input exceeds first-version 100000-character limit; split by explicit business scope")
    return {"manifest": str(path), "scope": data.get("scope", ""),
            "scope_complete": data.get("scope_complete", False), "level": "user_goal", "documents": docs}


def cite(doc, start, end=None):
    end = end or start
    return {"document_id": doc["id"], "start_line": start, "end_line": end,
            "quote": "\n".join(doc["lines"][start - 1:end])}


def validate_evidence(ref, documents, kind=None):
    if not isinstance(ref, dict):
        raise ContractError("Evidence must be an object")
    doc = documents.get(ref.get("document_id"))
    start, end, quote = ref.get("start_line"), ref.get("end_line"), ref.get("quote")
    if doc is None or (kind and doc["kind"] != kind):
        raise ContractError("Unknown or wrong-kind evidence document")
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(doc["lines"]):
        raise ContractError("Invalid evidence line range")
    if not isinstance(quote, str) or not quote.strip() or quote not in "\n".join(doc["lines"][start - 1:end]):
        raise ContractError("Evidence quote is not literal source text")
    return {"document_id": doc["id"], "file": doc["file"], "start_line": start, "end_line": end, "quote": quote}
