"""Check the style rules that a machine can check.

Uses the standard library, plus helm for the chart and uv for the lock
file. It checks how comprehensions wrap, but not how calls do, and no
types, naming or complexity.
"""

import ast
import io
import subprocess
import sys
import tokenize
import warnings
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).parent.parent
CODE_WIDTH = 79
TEXT_WIDTH = 72
CODE_FOLDERS = ('src', 'tests', 'scripts')
TEXT_SUFFIXES = {'.py', '.md', '.yaml', '.yml', '.toml', '.json', '.sh'}
SKIPPED_FOLDERS = {'dist', 'build', '__pycache__'}
LOG_METHODS = {
    'critical', 'debug', 'error', 'exception', 'info', 'log', 'warning'}
LOGGERS = {'log', 'logger', 'logging'}

type Problem = tuple[int, str]
type Comprehension = (
    ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp)


def lint_python(source: str, name: str = '<source>') -> list[Problem]:
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        try:
            compile(source, name, 'exec')
        except (SyntaxError, Warning) as error:
            return [(getattr(error, 'lineno', None) or 1, str(error))]
    tree = ast.parse(source)
    docstrings = docstring_lines(tree)
    return sorted([
        *line_widths(source, docstrings),
        *comment_widths(source),
        *quotes(source, docstrings),
        *logging_calls(tree),
        *unused_imports(tree),
        *comprehensions(tree, source),
    ])


def docstring_lines(tree: ast.Module) -> set[int]:
    lines: set[int] = set()
    owners = (
        ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        if isinstance(node, owners) and ast.get_docstring(node) is not None:
            text = node.body[0]
            lines.update(range(text.lineno, text.end_lineno + 1))
    return lines


def line_widths(source: str, docstrings: set[int]) -> Iterator[Problem]:
    for number, line in enumerate(source.splitlines(), 1):
        limit = TEXT_WIDTH if number in docstrings else CODE_WIDTH
        if len(line) > limit:
            yield number, f'line has {len(line)} characters, not {limit}'


def comment_widths(source: str) -> Iterator[Problem]:
    for token in tokens(source):
        if token.type != tokenize.COMMENT:
            continue
        end = token.end[1]
        if token.line.lstrip().startswith('#') and end > TEXT_WIDTH:
            yield token.start[0], f'comment ends at column {end}'


def quotes(source: str, docstrings: set[int]) -> Iterator[Problem]:
    for token in tokens(source):
        if token.type not in (tokenize.STRING, tokenize.FSTRING_START):
            continue
        if token.start[0] in docstrings or "'" in token.string:
            continue
        if token.type == tokenize.FSTRING_START and "'" in token.line:
            continue
        yield token.start[0], 'use single quotes'


def tokens(source: str) -> Iterator[tokenize.TokenInfo]:
    return tokenize.generate_tokens(io.StringIO(source).readline)


def logging_calls(tree: ast.Module) -> Iterator[Problem]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if (
                isinstance(target, ast.Attribute)
                and target.attr in LOG_METHODS
                and isinstance(target.value, ast.Name)
                and target.value.id in LOGGERS
                and any(
                    isinstance(arg, ast.JoinedStr)
                    for arg in node.args)):
            yield node.lineno, 'give the values to the logger as arguments'


def unused_imports(tree: ast.Module) -> Iterator[Problem]:
    imported: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name.split('.')[0]
                imported[name] = node.lineno
    used = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name)
    }
    for name, line in imported.items():
        if name not in used:
            yield line, f'{name} is imported but not used'


def comprehensions(tree: ast.Module, source: str) -> Iterator[Problem]:
    lines = source.splitlines()
    for node in ast.walk(tree):
        if not isinstance(node, Comprehension.__value__):
            continue
        if node.lineno == node.end_lineno:
            if not is_short(node):
                yield node.lineno, 'write one part of a comprehension per line'
        elif not all(
                starts_line(part, lines)
                for part in parts(node)):
            yield node.lineno, 'write one part of a comprehension per line'


def is_short(node: Comprehension) -> bool:
    [first, *others] = node.generators
    return (
        not others
        and not first.ifs
        and isinstance(first.target, ast.Name)
        and len(first.target.id) == 1)


def parts(node: Comprehension) -> Iterator[tuple[str, ast.expr]]:
    """Return the first expression of each part and the word before."""
    yield '', node.key if isinstance(node, ast.DictComp) else node.elt
    for generator in node.generators:
        yield 'async for' if generator.is_async else 'for', generator.target
        for condition in generator.ifs:
            yield 'if', condition


def starts_line(part: tuple[str, ast.expr], lines: list[str]) -> bool:
    word, expression = part
    number = expression.lineno - 1
    # The column counts bytes, not characters.
    start = lines[number].encode()[:expression.col_offset].decode()
    before = '\n'.join([*lines[:number], start])
    if word:
        # A long condition may start with a bracket and a new line.
        before = before.rstrip('( \n')
    return before.rpartition('\n')[2].strip('( ') == word


def trailing_space(source: str) -> Iterator[Problem]:
    for number, line in enumerate(source.split('\n'), 1):
        if line != line.rstrip():
            yield number, 'trailing whitespace'


def text_files() -> Iterator[Path]:
    for path in sorted(ROOT.rglob('*')):
        parts = path.relative_to(ROOT).parts
        hidden = any(
            part.startswith('.') and part != '.github'
            for part in parts)
        if hidden or SKIPPED_FOLDERS.intersection(parts):
            continue
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            yield path


def lint_files() -> int:
    count = 0
    for path in text_files():
        source = path.read_text(encoding='utf-8')
        problems = list(trailing_space(source))
        relative = path.relative_to(ROOT)
        if path.suffix == '.py' and relative.parts[0] in CODE_FOLDERS:
            problems += lint_python(source, str(relative))
        for line, message in problems:
            print(f'{relative}:{line}: {message}')
        count += len(problems)
    return count


def run(*argv: str) -> bool:
    done = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        print(f'{' '.join(argv)} failed:\n{done.stdout}{done.stderr}')
    return done.returncode == 0


def main() -> int:
    problems = lint_files()
    chart = run('helm', 'lint', '--strict', 'src/kubefix/charts/shop')
    locked = run('uv', 'lock', '--check')
    if problems or not chart or not locked:
        print(f'Lint failed with {problems} style problems.')
        return 1
    print('Lint passed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
