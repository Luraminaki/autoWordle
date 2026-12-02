"""Project conventions that Ruff cannot check, enforced on every Python file.

* Every function and method, private ones included, has a Google docstring whose
  ``Args:`` section names every parameter and which has ``Returns:`` /
  ``Yields:`` / ``Raises:`` sections when the function returns a value, yields or
  raises. Test functions only need a summary line (their name and arguments are
  fixtures, documented where they are defined).
* Names are imported from the module that defines them, never through another
  module that happens to import them.
* No string retypes the dotted name of a first-party module or attribute
  (``"pkg.module"``, ``"pkg.module.attr"``): take it from the code (``module.__name__``,
  ``module.logger.name``, ``monkeypatch.setattr(module, "attr", ...)``), or a rename leaves
  it silently pointing at nothing.
* No module grows past :data:`MAX_LINES`: a longer one is split by responsibility.
"""

import ast
import re
from pathlib import Path

import pytest

from scripts.profiling import read_profile

ROOT = Path(__file__).resolve().parent.parent
#: Directories scanned recursively: the package, its dev scripts and the tests.
SOURCE_DIRS = (ROOT / "autoWordle", ROOT / "scripts", ROOT / "tests")
#: First-party top-level packages and where they live.
PACKAGES = {
    "autoWordle": ROOT / "autoWordle",
    "scripts": ROOT / "scripts",
    "tests": ROOT / "tests",
}
#: Parameters never documented.
IMPLICIT_PARAMETERS = {"self", "cls"}
#: Decorators of members documented as attributes (no Returns section).
PROPERTY_DECORATORS = {"property", "cached_property"}
#: `typing.overload` stubs have no body: the implementation after them carries the docstring.
OVERLOAD_DECORATOR = "overload"
TEST_PREFIX = "test_"
#: Prefix (and suffix) of special names: ``__init__``, ``__all__``...
DUNDER = "__"
#: Longest module allowed (owner's rule): split by responsibility beyond it.
MAX_LINES = 500
_DOTTED_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")
#: Strings allowed to spell a first-party module, each with the reason no attribute can give it.
HARDCODED_NAME_ALLOWED: frozenset[str] = frozenset()
_PLANTED_PACKAGE = next(iter(PACKAGES))
_SECTION_ENTRY = re.compile(r"^\s{4}(\*{0,2}\w+)(?: \(.*?\))?:", re.MULTILINE)

Function = ast.FunctionDef | ast.AsyncFunctionDef


def python_files() -> list[Path]:
    """List the project's Python files.

    Returns:
        Every ``.py`` file of :data:`SOURCE_DIRS`, sorted.
    """
    return sorted(p for d in SOURCE_DIRS for p in d.rglob("*.py"))


def is_test_path(path: Path) -> bool:
    """Tell whether a project file belongs to the test suite.

    Args:
        path: Project file.

    Returns:
        Whether it lives under ``tests/``.
    """
    return path.is_relative_to(ROOT / "tests")


def own_nodes(function: Function) -> list[ast.AST]:
    """Collect the nodes of a function body, excluding nested functions, lambdas and classes.

    Args:
        function: Function to walk.

    Returns:
        The nodes that belong to ``function`` itself.
    """
    nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
    stack: list[ast.AST] = list(ast.iter_child_nodes(function))
    nodes: list[ast.AST] = []
    while stack:
        node = stack.pop()
        if isinstance(node, nested):
            continue
        nodes.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return nodes


def decorator_names(function: Function) -> set[str]:
    """Name the decorators of a function (``@x``, ``@a.x`` and ``@x(...)`` all give ``x``).

    Args:
        function: Decorated function.

    Returns:
        The decorator names.
    """
    names: set[str] = set()
    for decorator in function.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Attribute):
            names.add(target.attr)
    return names


def parameters(function: Function) -> list[str]:
    """List the parameters a docstring must document.

    Args:
        function: Function to inspect.

    Returns:
        Parameter names, ``*args`` and ``**kwargs`` with their stars.
    """
    args = function.args
    names = [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    if args.vararg:
        names.append(f"*{args.vararg.arg}")
    if args.kwarg:
        names.append(f"**{args.kwarg.arg}")
    return [n for n in names if n not in IMPLICIT_PARAMETERS]


def section(docstring: str, title: str) -> str | None:
    """Extract a Google docstring section.

    Args:
        docstring: Cleaned docstring.
        title: Section title, e.g. ``Args``.

    Returns:
        The indented body of the section, or ``None`` if absent.
    """
    match = re.search(rf"^{title}:\n((?:[ \t]+.*\n?|\n)*)", docstring, re.MULTILINE)
    return match.group(1) if match else None


def args_problems(function: Function, doc: str) -> list[str]:
    """Check that the ``Args:`` section names every parameter.

    Args:
        function: Function to check.
        doc: Its cleaned docstring.

    Returns:
        The problem, if any.
    """
    expected = parameters(function)
    if not expected:
        return []
    args = section(doc, "Args")
    listed = set(_SECTION_ENTRY.findall(args)) if args is not None else set()
    missing = [p for p in expected if p not in listed and p.lstrip("*") not in listed]
    return [f"Args section misses {missing}"] if missing else []


def returns_value(nodes: list[ast.AST]) -> bool:
    """Tell whether a function body returns something other than ``None``.

    Args:
        nodes: The function's own nodes (see :func:`own_nodes`).

    Returns:
        Whether a ``return`` carries a value.
    """
    return any(
        isinstance(n, ast.Return)
        and n.value is not None
        and not (isinstance(n.value, ast.Constant) and n.value.value is None)
        for n in nodes
    )


def needed_sections(function: Function) -> list[str]:
    """Name the sections a function's body calls for.

    Args:
        function: Function to inspect.

    Returns:
        Among ``Yields``, ``Returns`` and ``Raises``, those it needs.
    """
    nodes = own_nodes(function)
    decorators = decorator_names(function)
    yields = any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in nodes)
    raises = any(isinstance(n, ast.Raise) and n.exc is not None for n in nodes)
    is_attribute = bool(decorators & PROPERTY_DECORATORS) or function.name == "__init__"
    wanted = {
        "Yields": yields,
        "Returns": returns_value(nodes) and not yields and not is_attribute,
        "Raises": raises,
    }
    return [title for title, needed in wanted.items() if needed]


def section_problems(function: Function, doc: str) -> list[str]:
    """Check the ``Returns:`` / ``Yields:`` / ``Raises:`` sections against the body.

    Args:
        function: Function to check.
        doc: Its cleaned docstring.

    Returns:
        One message per missing section.
    """
    return [
        f"no {title} section" for title in needed_sections(function) if section(doc, title) is None
    ]


def docstring_problems(function: Function, is_test_file: bool) -> list[str]:
    """Check one function's docstring against the conventions.

    Args:
        function: Function to check.
        is_test_file: Whether the function lives in a test module.

    Returns:
        One message per problem (empty when the docstring is complete).
    """
    if OVERLOAD_DECORATOR in decorator_names(function):
        return []
    doc = ast.get_docstring(function)
    if not doc:
        return ["no docstring"]
    if is_test_file and function.name.startswith(TEST_PREFIX):
        return []
    return [*args_problems(function, doc), *section_problems(function, doc)]


def module_path(module: str) -> Path | None:
    """Locate a first-party module.

    Args:
        module: Dotted module name.

    Returns:
        Its file (``__init__.py`` for a package), or ``None`` if not first-party.
    """
    head, *rest = module.split(".")
    if head not in PACKAGES:
        return None
    base = PACKAGES[head].joinpath(*rest)
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def defined_names(path: Path) -> set[str]:
    """List the names a module defines at its top level (not the ones it imports).

    Args:
        path: Module file.

    Returns:
        Functions, classes, ``type`` aliases (PEP 695) and assigned names.
    """
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names.update(n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name))
    return names


def relative(path: Path) -> str:
    """Express a path relative to the repository, for readable test ids.

    Args:
        path: Project file.

    Returns:
        The repository-relative path.
    """
    return str(path.relative_to(ROOT))


@pytest.mark.parametrize("path", python_files(), ids=relative)
def test_every_function_has_a_complete_docstring(path: Path) -> None:
    """Every function documents its arguments, return value, yields and exceptions."""
    is_test_file = path.name.startswith(TEST_PREFIX)
    problems = [
        f"line {node.lineno} {node.name}: {problem}"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        for problem in docstring_problems(node, is_test_file)
    ]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("path", python_files(), ids=relative)
def test_names_are_imported_from_their_defining_module(path: Path) -> None:
    """``from X import Y`` only when ``Y`` is defined in ``X`` (or is a submodule of ``X``)."""
    problems: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.ImportFrom) or node.module is None or node.level:
            continue
        source = module_path(node.module)
        if source is None:
            continue
        names = defined_names(source)
        problems += [
            f"line {node.lineno}: {alias.name} is not defined in {node.module}"
            for alias in node.names
            if alias.name not in names and module_path(f"{node.module}.{alias.name}") is None
        ]
    assert not problems, "\n".join(problems)


def names_first_party(text: str) -> bool:
    """Tell whether a string is the dotted name of a first-party module or of an attribute of one.

    Args:
        text: A string constant from the code.

    Returns:
        Whether it spells ``pkg.module`` or ``pkg.module.attr`` for a module of :data:`PACKAGES`
        (a bare package name is not flagged: :data:`PACKAGES` itself has to spell it).
    """
    if not _DOTTED_NAME.fullmatch(text):
        return False
    return module_path(text) is not None or module_path(text.rpartition(".")[0]) is not None


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        # Built, not written out: as literals they would trip the rule they test.
        (f"{_PLANTED_PACKAGE}.webapp.app_state", True),
        (f"{_PLANTED_PACKAGE}.webapp.app_state.build_state", True),
        (_PLANTED_PACKAGE, False),
        (f"{_PLANTED_PACKAGE}.webapp.app_state is slow", False),
        ("numpy.typing", False),
        ("config.json", False),
    ],
)
def test_planted_module_names_are_recognised(text: str, flagged: bool) -> None:
    """The detector flags dotted first-party names only, not prose, files or other packages."""
    assert names_first_party(text) is flagged


@pytest.mark.parametrize("path", python_files(), ids=relative)
def test_no_string_retypes_a_first_party_name(path: Path) -> None:
    """Module, logger and monkeypatch-target names come from the code, not from a string."""
    problems = [
        f"line {node.lineno}: {node.value!r}: take it from the module instead"
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value not in HARDCODED_NAME_ALLOWED
        and names_first_party(node.value)
    ]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("path", python_files(), ids=relative)
def test_modules_stay_short(path: Path) -> None:
    """No module grows past :data:`MAX_LINES` lines."""
    lines = len(path.read_text(encoding="utf-8").splitlines())
    assert lines <= MAX_LINES, f"{lines} lines: split it by responsibility"


_PLANTED_DOCSTRINGS = '''
def undocumented_args(a, *rest, **options):
    """Summary.

    Args:
        a: Documented.
    """
    return a


def generator():
    """Summary."""
    yield 1


def raiser():
    """Summary."""
    raise ValueError


def bare(): ...


@overload
def stub(value: int) -> int: ...


class Holder:
    @property
    def value(self):
        """The value."""
        return 1

    def __init__(self, size):
        """Keep the size.

        Args:
            size: Kept.
        """
        self.size = size
'''


def test_planted_docstring_gaps_are_found() -> None:
    """Missing arguments, sections and docstrings are found; properties, ``__init__``, stubs pass.

    The stubs are ``typing.overload`` declarations: their implementation is documented.
    """
    problems = {
        node.name: docstring_problems(node, is_test_file=False)
        for node in ast.walk(ast.parse(_PLANTED_DOCSTRINGS))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    assert problems == {
        "undocumented_args": ["Args section misses ['*rest', '**options']", "no Returns section"],
        "generator": ["no Yields section"],
        "raiser": ["no Raises section"],
        "bare": ["no docstring"],
        "stub": [],
        "value": [],
        "__init__": [],
    }


def test_planted_re_export_is_found() -> None:
    """A name a module only imports is not one it defines; its own constants and submodules are."""
    state_module = module_path(f"{_PLANTED_PACKAGE}.webapp.app_state")

    assert state_module is not None
    assert "SESSIONS_DB_FILE" in defined_names(state_module)
    assert "dataclasses" not in defined_names(state_module)
    assert module_path(f"{_PLANTED_PACKAGE}.app") is not None
    assert module_path("pathlib") is None


def test_planted_type_alias_is_a_definition() -> None:
    """A PEP 695 ``type`` alias is defined by its module, like an assigned name."""
    assert "FunctionKey" in defined_names(Path(read_profile.__file__))
