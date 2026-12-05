# backend/evaluation/prereg.py
"""Preregistration for held-out suites.

`--preregister` writes the exact configuration (model, prompt hashes, suite hash, engine
version) to docs/preregistration_<suite>.json. Commit that file BEFORE the first measured run:
git's history then proves the configuration was fixed in advance, and every report states
whether the run still matches it."""
import json
import os
from datetime import datetime, timezone

DOCS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "docs")


def path_for(suite: str) -> str:
    return os.path.join(DOCS_DIR, f"preregistration_{suite}.json")


def load(suite: str) -> dict | None:
    p = path_for(suite)
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def register(suite: str, system: str, meta: dict) -> str:
    """Records `meta` for one system ('engine' or 'baseline'). Refuses to overwrite a
    different existing registration: preregistration is meant to be immutable."""
    data = load(suite) or {"suite": suite, "registered": {}}
    existing = data["registered"].get(system)
    if existing and existing["meta"] != meta:
        raise SystemExit(
            f"A different {system} configuration is already preregistered for '{suite}'. "
            "Delete docs/preregistration_*.json only if you are knowingly starting a new, separately reported study."
        )
    data["registered"][system] = {"registered_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "meta": meta}
    os.makedirs(DOCS_DIR, exist_ok=True)
    with open(path_for(suite), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return path_for(suite)


def status_lines(suite: str, system: str, run_metas: list[dict]) -> list[str]:
    """Markdown lines saying whether the run matches its preregistration."""
    data = load(suite)
    reg = (data or {}).get("registered", {}).get(system)
    if not reg:
        return ["**Preregistration:** none found, so these results cannot be presented as held-out.", ""]
    clean = [m for m in run_metas if m]
    if len(clean) == 1 and clean[0] == reg["meta"]:
        return [f"**Preregistration:** matches the configuration registered at {reg['registered_at']} "
                f"(`docs/preregistration_{suite}.json`).", ""]
    differing = sorted({k for m in clean for k in set(m) | set(reg["meta"]) if m.get(k) != reg["meta"].get(k)})
    detail = f" Differing fields: {', '.join(differing)}." if differing else ""
    return [f"**Preregistration: DIFFERS.** The run does not match the configuration registered at "
            f"{reg['registered_at']}, so it must not be presented as a clean held-out result.{detail}", ""]
