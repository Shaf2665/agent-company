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
