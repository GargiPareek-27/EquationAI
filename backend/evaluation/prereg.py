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


def assert_run_allowed(suite: str, expected_model: str | None, model: str, system: str, meta: dict,
                       require_registration: bool = False) -> None:
    """Refuses to MEASURE under a configuration the suite was not defined for.

    Three protections, all against silently overwriting or mixing results:
      * a suite pinned to a model will not run under another one;
      * a suite whose model is chosen at preregistration time (require_registration) will not run until it has
        been preregistered, so the model is on record before anything is measured;
      * once a suite is preregistered, a changed prompt / engine / model is a different study and needs a new suite."""
    if expected_model and model != expected_model:
        raise SystemExit(
            f"Suite '{suite}' is defined for model '{expected_model}', but the current model is '{model}'.\n"
            f"Use the suite meant for that model, or set GEMINI_MODEL_NAME={expected_model}. "
            "Nothing was measured and nothing was overwritten."
        )
    reg = (load(suite) or {}).get("registered", {}).get(system)
    if require_registration and not reg:
        raise SystemExit(
            f"Suite '{suite}' has no pinned model, so it must be preregistered before it is measured: "
            f"set GEMINI_MODEL_NAME to the model you want, then run this script with --suite {suite} --preregister "
            "and commit the file. Nothing was measured."
        )
    if reg and reg["meta"] != meta:
        differing = sorted(k for k in set(meta) | set(reg["meta"]) if meta.get(k) != reg["meta"].get(k))
        raise SystemExit(
            f"The current {system} configuration differs from the preregistration for suite '{suite}' "
            f"(fields: {', '.join(differing)}).\nPreregistered results are never overwritten. To study a changed "
            "configuration, define a new suite name and preregister that. Nothing was measured."
        )
