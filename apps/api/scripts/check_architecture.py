"""Architecture rules for the Switchboard API, checked from source with ``ast``.

Run from ``apps/api``::

    uv run python scripts/check_architecture.py

Rules
-----
appointments-one-writer  SQL that writes ``appointments`` appears only in
                         ``switchboard.scheduling.repository``.
clock-is-injected        Only ``switchboard.core.clock`` asks what time it is.
env-only-in-settings     Only ``switchboard.core.settings`` reads the environment.
no-dynamic-imports       No ``importlib.import_module`` or ``__import__``.
no-relative-imports      Imports are absolute, so these rules cannot be sidestepped.
pure-time                The modules that compute time and slots import no database
                         driver, no configuration and no transaction code.

Each rule has a canary in ``tests/guardrails/canaries``: deliberately bad code
that must keep failing. If a rule stops firing, the test suite goes red.
"""

import ast
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

PACKAGE = "switchboard"
SETTINGS = f"{PACKAGE}.core.settings"
CLOCK = f"{PACKAGE}.core.clock"
REPOSITORY = f"{PACKAGE}.scheduling.repository"
PURE = frozenset(
    f"{PACKAGE}.scheduling.{name}"
    for name in ("localtime", "availability", "slots", "dates", "spoken")
)
PURE_MAY_IMPORT = frozenset({*PURE, f"{PACKAGE}.scheduling.intervals"})
STORAGE = frozenset({"alembic", "asyncpg", "sqlalchemy"})
ENV_NAMES = frozenset({"environ", "environb", "getenv", "getenvb", "putenv", "unsetenv"})
CLOCK_CALLS = frozenset({"now", "utcnow", "today"})
WRITES_APPOINTMENTS = re.compile(
    r"\b(insert\s+into|update|delete\s+from|merge\s+into|truncate(\s+table)?)\s+"
    r"(only\s+)?(public\.)?\"?appointments\b",
    re.IGNORECASE,
)
RULES = frozenset(
    {
        "appointments-one-writer",
        "clock-is-injected",
        "env-only-in-settings",
        "no-dynamic-imports",
        "no-relative-imports",
        "pure-time",
    }
)


@dataclass(frozen=True, order=True)
class Violation:
    module: str
    line: int
    rule: str
    message: str

    def render(self) -> str:
        return f"{self.module}:{self.line}: [{self.rule}] {self.message}"


def _check_import(module: str, base: str, name: str | None) -> Iterator[tuple[str, str]]:
    """Check one imported name. ``import a.b`` has ``name=None``."""
    top = base.split(".")[0]
    full = base if name is None else f"{base}.{name}"
    if module != SETTINGS and (top == "pydantic_settings" or (base == "os" and name in ENV_NAMES)):
        yield "env-only-in-settings", f"imports {full}; read configuration through {SETTINGS}"
    if module != CLOCK and top == "time":
        yield "clock-is-injected", f"imports {full}; take the time from {CLOCK}"
    if module in PURE:
        own = top == PACKAGE and base not in PURE_MAY_IMPORT and full not in PURE_MAY_IMPORT
        if own or top in STORAGE:
            yield "pure-time", f"imports {full}; this module only computes"


def _check_call(module: str, func: ast.expr) -> Iterator[tuple[str, str]]:
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    if name in {"__import__", "import_module"}:
        yield "no-dynamic-imports", "dynamic imports hide dependencies from this checker"
    if (
        module != CLOCK
        and isinstance(func, ast.Attribute)
        and name in CLOCK_CALLS
        and (
            (isinstance(func.value, ast.Name) and func.value.id in {"datetime", "date"})
            or (isinstance(func.value, ast.Attribute) and func.value.attr in {"datetime", "date"})
        )
    ):
        yield "clock-is-injected", f"calls {name}(); take the time from {CLOCK}"


def check_source(module: str, source: str) -> list[Violation]:
    """Check one module's source. ``module`` is its dotted name."""
    found: list[Violation] = []
    for node in ast.walk(ast.parse(source)):
        broken: list[tuple[str, str]] = []
        if isinstance(node, ast.Import):
            for alias in node.names:
                broken.extend(_check_import(module, alias.name, None))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                broken.append(("no-relative-imports", "use an absolute import"))
            else:
                for alias in node.names:
                    broken.extend(_check_import(module, node.module or "", alias.name))
        elif isinstance(node, ast.Attribute):
            if module != SETTINGS and node.attr in ENV_NAMES:
                broken.append(
                    ("env-only-in-settings", f"reads {node.attr}; use {SETTINGS} instead")
                )
        elif isinstance(node, ast.Call):
            broken.extend(_check_call(module, node.func))
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and module != REPOSITORY
            and WRITES_APPOINTMENTS.search(node.value)
        ):
            broken.append(("appointments-one-writer", f"writes appointments outside {REPOSITORY}"))
        line = getattr(node, "lineno", 1)
        found.extend(Violation(module, line, rule, message) for rule, message in broken)
    return sorted(set(found))


def module_name(path: Path, src_root: Path) -> str:
    parts = list(path.relative_to(src_root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def check_tree(src_root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in sorted((src_root / PACKAGE).rglob("*.py")):
        found.extend(check_source(module_name(path, src_root), path.read_text(encoding="utf-8")))
    return sorted(found)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    src_root = Path(args[0]) if args else Path(__file__).resolve().parents[1] / "src"
    violations = check_tree(src_root)
    for violation in violations:
        print(violation.render())
    modules = sum(1 for _ in (src_root / PACKAGE).rglob("*.py"))
    if violations:
        print(f"architecture: {len(violations)} violation(s) in {modules} modules", file=sys.stderr)
        return 1
    print(f"architecture: {modules} modules checked, no violations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
