"""Text on one line, for the lines models read."""


def one_line(text: str, limit: int | None = None) -> str:
    """`text` with every run of whitespace as one space and no space at the ends, cut to
    `limit` characters when one is given."""
    return " ".join(text.split())[:limit]
