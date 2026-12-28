"""The text side of speech: spotting a transcript that looped, and cutting a reply into
clauses so the first can be heard while the rest is still being made. No models here."""

import re

WORD = re.compile(r"[^\W_]+(?:[\u0900-\u097f]+[^\W_]*)*")
CLAUSE_END = re.compile(r"(?<=[.,;:?!।])\s+")
FASTEST_SPEECH = 5.0  # words a second; a normal pace is two to three
SHORTEST_CLAUSE = 10  # characters; the voice sounds poor on less


def looks_looped(transcript: str, seconds: float) -> bool:
    """Whether the recogniser got stuck repeating itself, as Whisper does on short audio.

    Two signs: more words than anyone can say in that time, or three or more words that
    come straight back ("next Friday afternoon next Friday afternoon").
    """
    words = WORD.findall(transcript.lower())
    if len(words) > 4 + FASTEST_SPEECH * seconds:
        return True
    return any(
        words[i : i + size] == words[i + size : i + 2 * size]
        for size in range(3, len(words) // 2 + 1)
        for i in range(len(words) - 2 * size + 1)
    )


def clauses(reply: str) -> list[str]:
    """Cut at punctuation, joining pieces too short to sound right on their own."""
    pieces: list[str] = []
    for piece in CLAUSE_END.split(reply.strip()):
        if pieces and len(pieces[-1]) < SHORTEST_CLAUSE:
            pieces[-1] = f"{pieces[-1]} {piece}"
        elif piece:
            pieces.append(piece)
    if len(pieces) > 1 and len(pieces[-1]) < SHORTEST_CLAUSE:
        last = pieces.pop()
        pieces[-1] = f"{pieces[-1]} {last}"
    return pieces
