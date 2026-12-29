"""One-line text: whitespace folded, optionally cut."""

from minemydinner.text_lines import one_line


def test_one_line():
    assert one_line("a\n b  c") == "a b c"
    assert one_line("abcdef", 3) == "abc"
