"""Atomic snapshots, optimistic concurrency and explicit invalidation."""
import json
import os
from copy import deepcopy
from pathlib import Path

from .contracts import ContractError, digest, utc_now


def new_state(name="ConsistencyCheck"):
    return {"schema_version": 1, "name": name, "version": 0,
            "documents": [], "requirements": [], "business_objects": [], "use_cases": [],
            "scenarios": [], "candidates": [], "candidate_relations": [], "models": [],
            "applicabilities": [], "retrievals": [], "mappings": [], "issues": [],
            "obligations": [], "obligation_baseline": None, "obligation_applicabilities": [],
            "obligation_mappings": [], "obligation_results": [], "requirement_assessments": [], "model_scopes": [],
            "feedback": [], "audit": [], "runs": [], "synonyms": [],
            "config": {"top_k": 5, "threshold": .15}, "dirty_model_types": [],
            "artifacts_stale": True, "checks_stale": True}


def log(state, event, **details):
    state["audit"].append({"time": utc_now(), "event": event, **details})


def invalidate(state, model_types=None, requirements_changed=False):
    types = set(model_types or [m["model_type"] for m in state["models"]])
    state["dirty_model_types"] = sorted(set(state["dirty_model_types"]) | types)
    # Review statuses are preserved for audit only in historical snapshots.
    # They cannot be silently reused after their premise changes.
    for key in ("mappings", "applicabilities", "retrievals", "issues", "obligation_applicabilities",
                "obligation_mappings", "obligation_results", "requirement_assessments", "model_scopes"):
        state[key] = [x for x in state.get(key,[]) if x.get("model_type") not in types]
    state["checks_stale"] = True
    if requirements_changed:
        state["artifacts_stale"] = True
        state['obligations']=[];state['obligation_baseline']=None


def baseline_fingerprint(state):
    return digest({k: state[k] for k in ("requirements", "business_objects", "use_cases", "synonyms")})


class ProjectStore:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def load(self):
        index = self.directory / "CURRENT"
        if not index.exists():
            raise ContractError("Project does not exist; initialize it first")
        version = int(index.read_text(encoding="utf-8"))
        return self.load_version(version)

    def load_version(self, version):
        if type(version) is not int or version < 1:
            raise ContractError("History version must be a positive integer")
        data = json.loads((self.directory / "history" / f"{version:06d}.json").read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or data.get("version") != version:
            raise ContractError("Invalid project snapshot")
        return data

    def versions(self):
        history = self.directory / "history"
        return sorted(int(p.stem) for p in history.glob('*.json') if p.stem.isdigit())

    def save(self, state, expected_version=None):
        self.directory.mkdir(parents=True, exist_ok=True)
        lock = self.directory / ".write.lock"
        try:
            handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise ContractError("Project is being written; retry after the other operation finishes") from None
        temp = self.directory / "CURRENT.tmp"
        snapshot_temp = None
        try:
            current = int((self.directory / "CURRENT").read_text()) if (self.directory / "CURRENT").exists() else 0
            expected = state["version"] if expected_version is None else expected_version
            if current != expected:
                raise ContractError("Project changed since it was loaded; reload before editing")
            updated = deepcopy(state)
            updated["version"] = current + 1
            history = self.directory / "history"
            history.mkdir(exist_ok=True)
            snapshot = history / f"{current+1:06d}.json"
            snapshot_temp = history / f"{current+1:06d}.tmp"
            if snapshot.exists():
                # A crash between snapshot and CURRENT is explicit, never overwrite history.
                raise ContractError("Orphan snapshot found; inspect history before recovery")
            with snapshot_temp.open("x", encoding="utf-8") as stream:
                json.dump(updated, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(snapshot_temp, snapshot)
            temp.write_text(str(current+1), encoding="utf-8")
            os.replace(temp, self.directory / "CURRENT")
            state["version"] = current + 1
        finally:
            os.close(handle)
            lock.unlink(missing_ok=True)
            temp.unlink(missing_ok=True)
            if snapshot_temp:
                snapshot_temp.unlink(missing_ok=True)
        return state
