"""Selector matching must not pass auto_id/title_re to pywinauto descendants()."""
from types import SimpleNamespace

from integrations.openstudio_selectors import Selector, find_descendants


class _El:
    def __init__(self, title: str, auto_id: str) -> None:
        self._title = title
        self.element_info = SimpleNamespace(automation_id=auto_id)

    def window_text(self) -> str:
        return self._title


class _Parent:
    """Mimics pywinauto 0.6.9: descendants() rejects auto_id/title_re."""

    def __init__(self, items):
        self.items = items
        self.calls = []

    def descendants(self, control_type=None, title=None, class_name=None):
        self.calls.append({"control_type": control_type, "title": title, "class_name": class_name})
        return [e for e in self.items if title is None or e.window_text() == title]


def test_auto_id_filtered_in_python():
    p = _Parent([_El("File name:", "1148"), _El("Other", "1001")])
    got = find_descendants(p, Selector(control_type="Edit", auto_id="1148"))
    assert [e.window_text() for e in got] == ["File name:"]
    assert p.calls == [{"control_type": "Edit", "title": None, "class_name": None}]


def test_title_re_filtered_in_python():
    p = _Parent([_El("Locate amp model", ""), _El("Replace", "")])
    got = find_descendants(p, Selector(control_type="Button", title_re=r"^Locate\b.*"))
    assert [e.window_text() for e in got] == ["Locate amp model"]
