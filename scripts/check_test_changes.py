"""Fail when a branch removes or skips tests that exist on the main branch without saying why.

A deleted or renamed test, a skip added to a test, its class or its class's setUp, or a changed
snapshot each need a line in a commit message on the branch:

    Test-Change: <test or file> -- <reason>

Tests the branch itself adds are free to change. The check catches the plain ways a test stops
running. It is no proof that a test still checks what it did: review is for that.

Usage: python scripts/check_test_changes.py [branch to compare with, default origin/main]
"""
import ast
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import PurePosixPath

DEFAULT_BASE = 'origin/main'
TEST_FILE_PATTERN = 'test*.py'  # the files `manage.py test` finds
SNAPSHOT_FOLDER = 'main/tests/snapshots/'
SKIP_NAMES = {
    'skip', 'skipIf', 'skipUnless', 'skipTest', 'SkipTest', 'expectedFailure',
    'skipIfDBFeature', 'skipUnlessDBFeature', 'skipUnlessAnyDBFeature',
}
REASON_PLACEHOLDER = '<reason>'
TRAILER = re.compile(r'^Test-Change:\s*(\S.*?)\s+--\s+(\S.*?)\s*$', re.MULTILINE)


def git(repo, *args):
    """Return git's output. A git failure ends the check as failed, never as passed."""
    result = subprocess.run(['git', '-C', repo, *args], capture_output=True, encoding='utf-8')
    if result.returncode != 0:
        sys.exit(f'The test-change check could not run: git {" ".join(args)} failed.\n{result.stderr}')
    return result.stdout


def skip_counts_by_test(source):
    """Map each test in a file, as Class.test_name, to the number of skips on it, on its classes and in
    their set-up."""
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)

    def is_skip(node):
        return getattr(node, 'id', None) in SKIP_NAMES or getattr(node, 'attr', None) in SKIP_NAMES

    def count_skips(function):
        """The skips that decorate a function, and those its body calls or raises."""
        decorating = sum(is_skip(inner) for decorator in function.decorator_list for inner in ast.walk(decorator))
        in_the_body = sum(
            (isinstance(inner, ast.Call) and is_skip(inner.func))
            or (isinstance(inner, ast.Raise) and inner.exc is not None and is_skip(inner.exc))
            for statement in function.body for inner in ast.walk(statement))
        return decorating + in_the_body

    counts = {}

    def visit(parent, prefix, skips_on_classes):
        for node in parent.body:
            if isinstance(node, ast.ClassDef):
                on_this_class = sum(is_skip(inner) for decorator in node.decorator_list for inner in ast.walk(decorator))
                in_its_set_up = sum(count_skips(inner) for inner in node.body
                                    if isinstance(inner, functions) and inner.name.startswith('setUp'))
                visit(node, f'{prefix}{node.name}.', skips_on_classes + on_this_class + in_its_set_up)
            elif isinstance(node, functions) and node.name.startswith('test'):
                counts[prefix + node.name] = skips_on_classes + count_skips(node)

    visit(ast.parse(source), '', 0)
    return counts


def changes_to_existing_tests(repo, base):
    """List (what happened, test or file) for each change the branch makes to tests that exist at base."""
    changes = []
    for line in git(repo, 'diff', '--name-status', '--no-renames', base, 'HEAD').splitlines():
        status, path = line.split('\t')
        if status == 'A':
            continue
        if path.startswith(SNAPSHOT_FOLDER):
            changes.append(('snapshot changed', path))
        elif fnmatch(PurePosixPath(path).name, TEST_FILE_PATTERN):
            if status == 'D':
                changes.append(('test file deleted', path))
                continue
            before = skip_counts_by_test(git(repo, 'show', f'{base}:{path}'))
            after = skip_counts_by_test(git(repo, 'show', f'HEAD:{path}'))
            module = path.removesuffix('.py').replace('/', '.')
            for test, skips in before.items():
                if test not in after:
                    changes.append(('test deleted or renamed', f'{module}.{test}'))
                elif after[test] > skips:
                    changes.append(('skip added', f'{module}.{test}'))
    return changes


def main(base_ref=DEFAULT_BASE, repo='.'):
    base = git(repo, 'merge-base', base_ref, 'HEAD').strip()
    changes = changes_to_existing_tests(repo, base)
    explained = {
        name for name, reason in TRAILER.findall(git(repo, 'log', '--format=%B', f'{base}..HEAD'))
        if reason != REASON_PLACEHOLDER}
    unexplained = [(what, name) for what, name in changes if name not in explained]
    print(f'Compared with {base_ref} at {base[:8]}: {len(changes)} changes to existing tests, '
          f'{len(unexplained)} without a reason.')
    if not unexplained:
        return 0
    for what, name in unexplained:
        print(f'  {what}: {name}')
    print('If these are intended, add these lines to a commit message on this branch, '
          'each with its reason:')
    for _, name in unexplained:
        print(f'  Test-Change: {name} -- {REASON_PLACEHOLDER}')
    return 1


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:2]))
