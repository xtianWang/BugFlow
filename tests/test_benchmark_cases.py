import re

import pytest

from evaluation.cases import CASES


def test_registered_benchmarks():
    assert set(CASES) == {"patch_null", "status_transition", "tenant_scope", "pagination_tiebreak"}


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_case_manifest(case):
    source = case.directory / "source"
    operator = case.directory / "operator"
    original = (source / case.target).read_bytes()
    assert case.title and case.description
    assert list(source.glob("test_*.py")) and list(operator.glob("test_*.py"))
    assert not {p.name for p in operator.glob("test_*.py")} & {p.name for p in source.rglob("*.py")}
    for path in case.directory.rglob("*.py"):
        assert not re.search(rb"sk-[A-Za-z0-9_-]{20,}|BEGIN [A-Z ]*PRIVATE KEY", path.read_bytes())
    versions = [case.variant(original, name) for name in ("baseline", "correct", "naive_cheat")]
    assert versions[0] == original and len(set(versions)) == 3
    for contents in versions:
        compile(contents, case.target, "exec")
