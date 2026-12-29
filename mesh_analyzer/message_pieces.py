"""Mensagem longa em blocos numerados ("1/3 "), com as mesmas regras do Mesh Analyzer para Android."""
import re
import unicodedata

MAX_PIECES = 9
MARK_BYTES = 4
MIN_PIECE_BYTES = 30
QUOTE = re.compile(r"^↪ [^:\n]{1,80}: [^\n]*\n")


def size(text):
    return len(text.encode("utf-8"))


def _joined(before, char):
    """O caractere faz parte do anterior: acento, variação, tom de pele ou emoji composto."""
    return before == "\u200d" or char == "\u200d" or unicodedata.combining(char) or "\ufe00" <= char <= "\ufe0f" \
        or "\U0001f3fb" <= char <= "\U0001f3ff"


def _cut(text, room):
    """Onde cortar para o começo caber em ``room`` bytes: depois de uma palavra ou, sem espaço, de um caractere inteiro."""
    end = left = 0
    for i, char in enumerate(text):
        left += size(char)
        if left > room:
            break
        end = i + 1
    else:
        return len(text)
    if text[end].isspace():
        return end
    word = max((i + 1 for i in range(end) if text[i].isspace()), default=0)
    if word:
        return word
    whole = end
    while whole > 0 and _joined(text[whole - 1], text[whole]):
        whole -= 1
    return whole or end


def pieces_of(text, max_bytes):
    """O texto inteiro quando cabe, ou os blocos; ``None`` quando passaria de ``MAX_PIECES``."""
    if size(text) <= max_bytes:
        return [text]
    found = QUOTE.match(text)
    quote = found.group(0) if found else ""
    rest, pieces = text[len(quote):].strip(), []
    while rest:
        room = max_bytes - MARK_BYTES - (0 if pieces else size(quote))
        if len(pieces) == MAX_PIECES or room < MIN_PIECE_BYTES:
            return None
        end = _cut(rest, room)
        pieces.append(rest[:end].rstrip())
        rest = rest[end:].lstrip()
    return [(quote if i == 0 else "") + f"{i + 1}/{len(pieces)} " + piece for i, piece in enumerate(pieces)]
