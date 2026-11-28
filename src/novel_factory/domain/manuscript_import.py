"""Locate bounded scene bodies in an existing manuscript without rewriting its text."""

import re

from novel_factory.domain.errors import DomainError

_MAX_SLOTS = 200
_MAX_NUMBER = 99_999
_UNIT_LEVEL = {"卷": 1, "章": 2, "场": 3}
_CHINESE_DIGITS = dict(zip("零一二三四五六七八九", range(10), strict=True))
_CHINESE_DIGITS.update({"〇": 0, "两": 2})
_POSITIONAL = re.compile(
    r"(?:([一二两三四五六七八九])千)?(?:零?([一二两三四五六七八九])百)?"
    r"(?:零?([一二两三四五六七八九]?)十)?(?:零?([一二两三四五六七八九]))?"
)
_ARABIC = re.compile(r"[0-9０-９]+")
_HEADING = re.compile(r"第[ \t　]*([0-9０-９零〇一二两三四五六七八九十百千]+)[ \t　]*([卷章场])(.*)")
_ATX = re.compile(r"#{1,6}[ \t]+(.+)")
_CLOSING_HASHES = re.compile(r"[ \t]+#+$")
_FENCE = re.compile(r"(`{3,}|~{3,})(.*)")
_TITLE_BOUNDARY = " \t　:：、.．—–-"


def _number(label):
    if _ARABIC.fullmatch(label):
        value = int(label) if len(label) <= 5 else 0
    elif all(char in _CHINESE_DIGITS for char in label):
        value = int("".join(str(_CHINESE_DIGITS[char]) for char in label)) if len(label) <= 5 else 0
    elif match := _POSITIONAL.fullmatch(label.replace("〇", "零")):
        value = sum(
            _CHINESE_DIGITS[digit or "一"] * place
            for digit, place in zip(match.groups(), (1000, 100, 10, 1), strict=True)
            if digit is not None
        )
    else:
        value = 0
    if not 1 <= value <= _MAX_NUMBER:
        raise DomainError("INVALID_ARGUMENT", "Manuscript heading has an invalid number")
    return value


def _headings(text):
    offset = 0
    fence = ""
    for line in text.splitlines(keepends=True):
        start, offset = offset, offset + len(line)
        candidate = line.strip()
        if start == 0:
            candidate = candidate.removeprefix("\ufeff").lstrip()
        if marker := _FENCE.fullmatch(candidate):
            delimiter, tail = marker.groups()
            if not fence:
                fence = delimiter
            elif delimiter.startswith(fence) and not tail:
                fence = ""
            continue
        if fence:
            continue
        markdown = _ATX.fullmatch(candidate)
        if markdown:
            candidate = _CLOSING_HASHES.sub("", markdown[1])
        match = _HEADING.fullmatch(candidate)
        if not match:
            continue
        number, unit, tail = match.groups()
        if tail and not markdown and tail[0] not in _TITLE_BOUNDARY:
            continue
        title = tail.lstrip(_TITLE_BOUNDARY).rstrip() or candidate
        yield start, offset, _UNIT_LEVEL[unit], number, title


def split_manuscript(text: str, start_volume: int, start_chapter: int) -> list[dict]:
    """Return scene slots and half-open Python string offsets into the source.

    Numbered headings can be plain lines or Markdown ATX headings. Unnumbered
    headings stay in the body. A prefix that shares a slot with the first
    numbered body extends that body's span, including any intervening heading.
    """
    if not isinstance(text, str) or not text.removeprefix("\ufeff").strip():
        raise DomainError("INVALID_ARGUMENT", "Manuscript needs nonblank text")
    if any(type(value) is not int or not 1 <= value <= _MAX_NUMBER
           for value in (start_volume, start_chapter)):
        raise DomainError("INVALID_ARGUMENT", "Manuscript start position is invalid")

    headings = list(_headings(text))
    if not any(level > 1 for _, _, level, _, _ in headings):
        return [{"volume": start_volume, "chapter": start_chapter, "position": 1,
                 "title": f"第{start_chapter}章 第1场", "start": 0, "end": len(text)}]

    volume, chapter, position = start_volume, start_chapter, 1
    level = 0
    start = 0
    title = None
    parts = []
    slots = set()
    declared = set()

    def add_body(end):
        if not text[start:end].strip():
            return
        slot = (volume, chapter, position)
        part = {"volume": volume, "chapter": chapter, "position": position,
                "title": title or f"第{chapter}章 第{position}场", "start": start, "end": end}
        if slot in slots:
            previous_slot, previous_level, previous = parts[-1]
            if slot != previous_slot or level <= previous_level:
                raise DomainError("INVALID_ARGUMENT", "Manuscript contains a repeated scene slot")
            part["start"] = previous["start"]
            parts[-1] = slot, level, part
            return
        if len(parts) == _MAX_SLOTS:
            raise DomainError("INVALID_ARGUMENT", "Manuscript exceeds 200 scenes")
        slots.add(slot)
        parts.append((slot, level, part))

    for heading_start, heading_end, next_level, label, heading_title in headings:
        add_body(heading_start)
        number = _number(label)
        if next_level == 1:
            volume, chapter, position = number, start_chapter if number == start_volume else 1, 1
            marker = (volume,)
        elif next_level == 2:
            chapter, position = number, 1
            marker = (volume, chapter)
        else:
            position = number
            marker = (volume, chapter, position)
        if marker in declared:
            raise DomainError("INVALID_ARGUMENT", "Manuscript contains a repeated heading position")
        declared.add(marker)
        level, start, title = next_level, heading_end, heading_title

    add_body(len(text))
    if not parts:
        raise DomainError("INVALID_ARGUMENT", "Manuscript headings contain no scene text")
    return [part for _, _, part in parts]
