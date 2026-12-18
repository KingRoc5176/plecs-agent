"""Regression tests for PLECS signal bends next to adjacent input ports."""
from agent.plecs.lint import _check_input_bends


def _pair(first, second, same=False, kind="Signal", rules=("R9",)):
    nets = [{"type": kind, "src": "A" if same else str(i), "src_terminal": 1,
             "links": [{"to": "Gate", "to_terminal": i, "points": points}],
             "line_range": [1, 2]} for i, points in enumerate((first, second), 2)]
    result = []
    _check_input_bends(result, nets, rules)
    return result


def test_gate_bend_clearance():
    upper = [(1505, 525), (1505, 520)]
    lower = [(1505, 555), (1505, 530)]
    assert [item.code for item in _pair(upper, lower)] == ["R9"]
    assert not _pair([], lower)
    assert not _pair([(1490, 525), (1490, 520)], lower)
    assert not _pair([(1505, 500), (1505, 520)], lower)
    assert not _pair(upper, lower, same=True)
    assert not _pair(upper, lower, kind="Wire")
    assert not _pair(upper, lower, rules=["R5"])


def test_horizontal_bend_overlap():
    issues = _pair([(40, 20), (80, 20)], [(100, 20), (60, 20)])
    assert len(issues) == 1 and "y=20" in issues[0].message

