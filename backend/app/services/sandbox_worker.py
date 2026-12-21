# backend/app/services/sandbox_worker.py
"""
Layer 3 of the sandbox: runs a whole plan inside a separate Python process.

Protocol: reads ONE JSON request on stdin, writes JSON lines on stdout
(one per completed step, then final answers and the self-check outcome).
Lines are flushed as they happen, so if the process is killed on timeout
the parent still knows exactly which step it was on.

Started by symbolic_engine.py as `python -E -m app.services.sandbox_worker`
with a minimal environment (the Gemini API key is never passed down).
"""
import ast
import io
import json
import sys

try:  # POSIX only; Windows relies on the wall-clock timeout alone
    import resource
except ImportError:  # pragma: no cover
    resource = None

MEMORY_LIMIT_BYTES = 2 * 1024 ** 3
CPU_LIMIT_SECONDS = 60


def _apply_resource_limits() -> None:
    if resource is None:
        return
    for limit, value in (
        (getattr(resource, "RLIMIT_AS", None), MEMORY_LIMIT_BYTES),
        (getattr(resource, "RLIMIT_CPU", None), CPU_LIMIT_SECONDS),
    ):
        if limit is None:
            continue
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):
            pass


def _resolve_final_value(name, namespace, user_names):
    """Value of a declared final-answer variable.

    LLMs sometimes declare the *unknown* (e.g. `l`) instead of the variable
    holding its value. If `name` still holds its own bare Symbol, look for
    the solution dict (e.g. from solve()) that maps it to a value."""
    import sympy

    if name not in namespace:
        return None
    value = namespace[name]
    if isinstance(value, sympy.Symbol) and str(value) == name:
        for var in reversed(user_names):
            candidate = namespace.get(var)
            if isinstance(candidate, (list, tuple)) and candidate and isinstance(candidate[0], dict):
                candidate = candidate[0]
            if isinstance(candidate, (dict, sympy.Dict)) and value in candidate:
                return candidate[value]
        return None
    return value


def main() -> None:
    _apply_resource_limits()
    request = json.loads(sys.stdin.read())

    real_stdout = sys.stdout
    sys.stdout = io.StringIO()  # swallow anything the executed code prints

    def emit(obj: dict) -> None:
        real_stdout.write(json.dumps(obj) + "\n")
        real_stdout.flush()

    import sympy
    from app.services.comparison import canonicalize, values_match
    from app.services.result_formatting import clean_result, evaluate_value, to_latex
    from app.services.safe_eval import (
        UnsafeCodeError, eval_expression, make_namespace, validate_code,
    )

    namespace = make_namespace()
    user_names: list[str] = []
    last_value = None
    failed = False

    for index, step in enumerate(request["steps"]):
        code = step["code"].strip()
        try:
            try:
                tree = validate_code(code, "eval")
                value = eval(compile(tree, "<plan-step>", "eval"), namespace)
                last_value = value
                emit({"type": "step", "index": index, "result": clean_result(value),
                      "latex": to_latex(value)})
                continue
            except SyntaxError:
                pass  # not a single expression -> statement(s)

            before = dict(namespace)
            exec(compile(validate_code(code, "exec"), "<plan-step>", "exec"), namespace)
            changed = {
                k: v for k, v in namespace.items()
                if k != "__builtins__" and (k not in before or v is not before[k])
            }
            for k in changed:
                if k in user_names:
                    user_names.remove(k)
                user_names.append(k)

            if len(changed) > 1:
                last_value = dict(changed)
                result = str({k: clean_result(v) for k, v in changed.items()})
                latex = None
            elif len(changed) == 1:
                last_value = next(iter(changed.values()))
                result, latex = clean_result(last_value), to_latex(last_value)
            else:
                last_value, result, latex = None, "OK", None
            emit({"type": "step", "index": index, "result": result, "latex": latex})
        except UnsafeCodeError as e:
            emit({"type": "step", "index": index, "result": f"ERROR: Blocked unsafe code: {e}", "latex": None})
            failed = True
            break
        except BaseException as e:  # noqa: BLE001 - includes MemoryError / RecursionError
            emit({"type": "step", "index": index, "result": f"ERROR: {e}" if str(e) else f"ERROR: {type(e).__name__}",
                  "latex": None})
            failed = True
            break

    if failed:
        return

    # ---- final answers -------------------------------------------------
    answers, missing = [], []
    for name in request.get("final_vars", []):
        value = _resolve_final_value(name, namespace, user_names)
        if value is None:
            missing.append(name)
        else:
            answers.append({"name": name, "value": clean_result(value), "latex": to_latex(value),
                            "_obj": value})
    if answers or missing:
        emit({"type": "final", "missing": missing,
              "answers": [{k: v for k, v in a.items() if k != "_obj"} for a in answers]})
    if missing:
        return  # an incomplete answer is never compared or presented as a result
    if answers:
        executed_value = answers[0]["_obj"] if len(answers) == 1 else tuple(a["_obj"] for a in answers)
    else:
        executed_value = last_value

    # ---- self-check: LLM's independently claimed answer vs the engine ----
    expected_text = request.get("expected")
    grading = bool(request.get("grading"))
    if expected_text:
        try:
            if grading:
                # Grading against a GROUND TRUTH: evaluate it in a fresh namespace, so constants like I mean the
                # constants, never something the plan redefined.
                expected_value = eval_expression(expected_text)
            else:
                try:
                    expected_value = eval_expression(expected_text, namespace)
                except Exception:
                    expected_value = eval_expression(expected_text)  # fresh namespace fallback
            comparable, _ = evaluate_value(executed_value)
            expected_comparable, _ = evaluate_value(expected_value)
            if grading:
                comparable, expected_comparable = canonicalize(comparable), canonicalize(expected_comparable)
            matched = values_match(comparable, expected_comparable)
            emit({"type": "self_check", "status": "match" if matched else "mismatch",
                  "detail": f"LLM claimed: {expected_text} | Engine computed: "
                            f"{clean_result(executed_value)}"})
        except Exception as e:  # noqa: BLE001
            emit({"type": "self_check", "status": "unavailable", "detail": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
