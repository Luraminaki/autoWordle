"""Run the frontend's Node unit tests (`tests/js/`), so pytest stays the single entry point.

They need Node only (no npm package): the modules under test are plain ES modules, run
against the fake DOM of `tests/js/support/`.
"""

import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
#: The Node test files, as the glob `node --test` expands itself (same as `npm test`).
NODE_TEST_GLOB = "tests/js/**/*.test.mjs"
#: The Node executable, or None when it isn't installed.
NODE = shutil.which("node")
#: Upper bound for the whole Node run: a hung test must fail, not stall the suite.
NODE_RUN_TIMEOUT_SECONDS = 120
#: The TAP summary line counting passed tests: a glob matching no file passes nothing.
_PASSED = re.compile(r"^# pass (\d+)$", re.MULTILINE)


@pytest.mark.skipif(NODE is None, reason="node is not on PATH: the JS unit tests need Node >= 24")
def test_frontend_unit_tests_pass() -> None:
    """Every `node --test` file of `tests/js/` passes."""
    assert NODE is not None
    result = subprocess.run(
        [NODE, "--test", "--test-reporter=tap", NODE_TEST_GLOB],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=NODE_RUN_TIMEOUT_SECONDS,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    passed = _PASSED.search(result.stdout)
    assert passed is not None, result.stdout
    assert int(passed.group(1)) > 0
