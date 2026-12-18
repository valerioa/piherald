"""Split a news crawl so each piece can become its own texture."""


def split_crawl(text: str, limit: int) -> list[str]:
    """Break ``text`` into pieces no longer than ``limit`` characters.

    The pieces join back to ``text``. A split prefers the last space that
    still fits in the piece.
    """
    if limit < 1:
        raise ValueError("limit")
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + limit)
        if end < len(text):
            split = text.rfind(" ", start, end)
            if split > start:
                end = split + 1
        if end <= start:
            end = min(len(text), start + limit)
        pieces.append(text[start:end])
        start = end
    return pieces
