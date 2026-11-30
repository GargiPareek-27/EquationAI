# backend/app/services/safe_eval.py
"""
Layer 1 + 2 of the sandbox: static validation and a restricted namespace
for LLM-generated SymPy code.

Defence in depth - this module is only part of the picture:

  1. AST validation (this file): rejects imports, dunder / private
     attribute access, f-strings, and any string literal that could be
     handed to SymPy's eval-based string parser. This closes the classic
     `().__class__.__bases__[0].__subclasses__()` escape and the
     `simplify("__import__('os')...")` SymPy-parser escape.
  2. Restricted namespace (this file): curated builtins; SymPy submodules,
     `sympify`, `parse_expr`, `lambdify`, printers and plotting helpers are
     removed, so there is no attribute path from SymPy to `os`.
  3. Process isolation (sandbox_worker.py / symbolic_engine.py): the code
     runs in a separate interpreter with a clean environment (no API key),
     a hard wall-clock timeout and CPU / memory limits.

Why strings are restricted: SymPy's string parser (`sympify`, and every
SymPy function that receives a string) uses eval() with real builtins in
scope. A string without ( ) [ ] { } . quotes or operators such as * / %
cannot encode a call, an attribute access or a format-string attack, so
those are allowed (symbol names, `dir='+'`, `hint='separable'`) and
everything else is rejected.
"""
import ast
import re
import types

import sympy


class UnsafeCodeError(Exception):
    """Raised when generated code is rejected by the static validator."""


# ---------------------------------------------------------------- namespace

BANNED_SYMPY_NAMES = {
    # string -> eval parsers / code generation
    "sympify", "parse_expr", "lambdify", "evaluate",
    # anything that turns objects into arbitrary text or prints to stdout
    "srepr", "sstr", "latex", "pretty", "pprint", "pretty_print", "mathml",
    "print_latex", "print_mathml", "print_tree", "print_ccode", "print_fcode",
    "print_gtk", "python", "ccode", "fcode", "jscode", "julia_code",
    "octave_code", "rust_code", "rcode", "glsl_code", "maple_code",
    "mathematica_code", "smtlib_code", "cxxcode",
    # side effects: files, subprocesses, windows, test runners
    "preview", "init_session", "init_printing", "interactive_traversal",
    "test", "doctest", "plot", "plot_implicit", "plot3d", "plot_parametric",
    "plot3d_parametric_line", "plot3d_parametric_surface", "textplot",
}


def _build_sympy_names() -> dict:
    names = {}
    for name in dir(sympy):
        if name.startswith("_") or name in BANNED_SYMPY_NAMES:
            continue
        obj = getattr(sympy, name)
        # Modules (sympy.core, sympy.utilities, ...) expose `os`, `sys`, ...
        # through plain attribute chains, so they must never be reachable.
        if isinstance(obj, types.ModuleType):
            continue
        names[name] = obj
    return names


SAFE_SYMPY_NAMES = _build_sympy_names()

SAFE_BUILTINS = {
    "min": min,
    "max": max,
    "sum": sum,
    "abs": abs,
    "len": len,
    "round": round,
    "sorted": sorted,
    "list": list,
    "tuple": tuple,
    "dict": dict,
    "set": set,
    "int": int,
    "float": float,
    "bool": bool,
    "range": range,
    "zip": zip,
    "enumerate": enumerate,
}


def make_namespace() -> dict:
    """Fresh execution namespace: SymPy names + its OWN copy of the safe
    builtins (so one run can never tamper with another's builtins)."""
    namespace = dict(SAFE_SYMPY_NAMES)
    namespace["__builtins__"] = dict(SAFE_BUILTINS)
    return namespace


# --------------------------------------------------------------- validation

_SAFE_STRING_RE = re.compile(r"^[A-Za-z0-9_ ,:+\-]{0,64}$")

_FORBIDDEN_NODES = (
    ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef,
    ast.AsyncFunctionDef, ast.Await, ast.Yield, ast.YieldFrom, ast.With,
    ast.AsyncWith, ast.AsyncFor, ast.JoinedStr, ast.FormattedValue,
    ast.Delete,
)


class _Validator(ast.NodeVisitor):
    def generic_visit(self, node):
        if isinstance(node, _FORBIDDEN_NODES):
            raise UnsafeCodeError(f"'{type(node).__name__}' is not allowed")
        super().generic_visit(node)

    def visit_Attribute(self, node):
        if node.attr.startswith("_"):
            raise UnsafeCodeError(f"access to private attribute '{node.attr}' is not allowed")
        self.generic_visit(node)

    def visit_Name(self, node):
        if node.id.startswith("__"):
            raise UnsafeCodeError(f"name '{node.id}' is not allowed")
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, bytes):
            raise UnsafeCodeError("bytes literals are not allowed")
        if isinstance(node.value, str) and not _SAFE_STRING_RE.match(node.value):
            raise UnsafeCodeError(
                "string literals may only contain letters, digits, spaces and , : + - "
                "(use plain symbol names; do not pass expressions as strings)"
            )

    def visit_FunctionDef(self, node):
        if node.decorator_list:
            raise UnsafeCodeError("decorators are not allowed")
        for arg in node.args.args + node.args.kwonlyargs:
            if arg.arg.startswith("__"):
                raise UnsafeCodeError("dunder argument names are not allowed")
        self.generic_visit(node)


def validate_code(code: str, mode: str = "exec") -> ast.AST:
    """Parses and statically validates code. Returns the AST.
    Raises SyntaxError for invalid syntax and UnsafeCodeError for blocked constructs."""
    tree = ast.parse(code, mode=mode)
    _Validator().visit(tree)
    return tree


# ---------------------------------------------------------------- execution

def run_in_sandbox(code: str, namespace: dict, validate: bool = True) -> None:
    """Executes `code` with restricted builtins and SymPy names available.
    `namespace` is used as both globals and locals and is mutated in place.
    Missing SymPy names / builtins are filled in; anything the caller
    already put in `namespace` is left untouched.

    `validate=False` skips the AST check, which exists so tests can prove
    the builtin restriction (layer 2) holds on its own."""
    tree = validate_code(code, "exec") if validate else ast.parse(code, mode="exec")
    namespace.setdefault("__builtins__", dict(SAFE_BUILTINS))
    for name, value in SAFE_SYMPY_NAMES.items():
        namespace.setdefault(name, value)
    exec(compile(tree, "<plan-step>", "exec"), namespace)


def _autodefine_names(tree: ast.AST, namespace: dict) -> None:
    """Names used in an expression that don't exist yet become Symbols
    (e.g. C1, C2 in a general solution), or Functions when they are called
    (e.g. y(x)). An applied function like y(x) that is then called as y(x)
    is unwrapped to its undefined function so the call works."""
    called = {
        n.func.id for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    loaded = {
        n.id for n in ast.walk(tree)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
    }
    for name in loaded:
        if name in called:
            current = namespace.get(name)
            if current is None:
                namespace[name] = sympy.Function(name)
            elif isinstance(current, sympy.core.function.AppliedUndef):
                namespace[name] = current.func
        elif name not in namespace and name not in namespace["__builtins__"]:
            namespace[name] = sympy.Symbol(name)


def eval_expression(text: str, namespace: dict | None = None):
    """Safely evaluates a single expression string (e.g. the LLM's claimed
    answer, or an engine result printed as text) and returns the object.
    Uses a COPY of `namespace`, so auto-created Symbols never leak back."""
    tree = validate_code(text.strip(), "eval")
    local = dict(namespace) if namespace is not None else make_namespace()
    local.setdefault("__builtins__", dict(SAFE_BUILTINS))
    for name, value in SAFE_SYMPY_NAMES.items():
        local.setdefault(name, value)
    _autodefine_names(tree, local)
    return eval(compile(tree, "<expression>", "eval"), local)
