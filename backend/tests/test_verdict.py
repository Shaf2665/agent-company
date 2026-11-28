# A review must give an explicit verdict. Run: python -m pytest tests/test_verdict.py -n 0
import pytest

import engine


@pytest.mark.parametrize("out,want", [
    ("VERDICT: APPROVE\n- fine", "approve"),
    ("verdict: changes\n- fix the header", "changes"),
    ("Verdict:APPROVE", "approve"),
    ("I approve of the changes", None),
    ("The verdict is in: looks good", None),
    ("", None),
    ("Some notes.\nVERDICT: CHANGES\nlater: VERDICT: APPROVE", "changes"),
])
def test_verdict(out, want):
    assert engine.verdict(out) == want


@pytest.mark.parametrize("out,want", [
    ("**VERDICT:** APPROVE\n- fine", "approve"),
    ("VERDICT: **CHANGES**", "changes"),
    ("**VERDICT: APPROVE**", "approve"),
    ("## Verdict: changes", "changes"),
    ("I cannot give VERDICT: APPROVE yet, the tests fail.\nVERDICT: CHANGES", "changes"),
    ("I cannot give VERDICT: APPROVE yet.", None),
])
def test_verdict_in_markdown_and_only_at_a_line_start(out, want):
    assert engine.verdict(out) == want
