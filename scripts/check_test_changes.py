"""Fail when a branch removes or skips tests that exist on the main branch without saying why.

A deleted or renamed test, a skip added or changed on a test, its class, a class that one inherits
from in the same file or their setUp, or a changed snapshot each need a line in a commit message on
the branch:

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


def skips_by_test(source):
    """Map each test a file runs, as Class.test_name, to the skips that apply to it: those on the test, on its
    class and in the class's set-up, the same for each class in the file it inherits from, and those at the top
    of the file. A test a class inherits is listed under that class as well, as it runs there too."""
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)

    def is_skip(node):
        return getattr(node, 'id', None) in SKIP_NAMES or getattr(node, 'attr', None) in SKIP_NAMES

    def decorating(node):
        return {ast.dump(decorator) for decorator in node.decorator_list
                if any(is_skip(inner) for inner in ast.walk(decorator))}

    def called_in(statements):
        """The skips the statements call or raise."""
        return {ast.dump(inner) for statement in statements for inner in ast.walk(statement)
                if (isinstance(inner, ast.Call) and is_skip(inner.func))
                or (isinstance(inner, ast.Raise) and inner.exc is not None and is_skip(inner.exc))}

    def skips_of(function):
        return decorating(function) | called_in(function.body)

    tree = ast.parse(source)
    classes = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    at_the_top = called_in(node for node in tree.body if not isinstance(node, (ast.ClassDef, *functions)))

    def tests_and_skips(name, seen=()):
        """A class's tests, each with its own skips, and the skips on the class, with those it inherits."""
        node, tests, on_the_class = classes[name], {}, set()
        for base in reversed(node.bases):
            if getattr(base, 'id', None) in classes and base.id not in seen:
                inherited_tests, inherited_skips = tests_and_skips(base.id, (*seen, name))
                tests.update(inherited_tests)
                on_the_class |= inherited_skips
        for inner in node.body:
            if isinstance(inner, functions) and inner.name.startswith('test'):
                tests[inner.name] = skips_of(inner)
            elif isinstance(inner, functions) and inner.name.startswith('setUp'):
                on_the_class |= skips_of(inner)
        return tests, on_the_class | decorating(node)

    skips = {}
    for name in classes:
        tests, on_the_class = tests_and_skips(name)
        for test, on_the_test in tests.items():
            skips[f'{name}.{test}'] = on_the_test | on_the_class | at_the_top
    return skips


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
            before = skips_by_test(git(repo, 'show', f'{base}:{path}'))
            after = skips_by_test(git(repo, 'show', f'HEAD:{path}'))
            module = path.removesuffix('.py').replace('/', '.')
            for test, skips in before.items():
                if test not in after:
                    changes.append(('test deleted or renamed', f'{module}.{test}'))
                elif after[test] - skips:
                    changes.append(('skip added or changed', f'{module}.{test}'))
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
