"""
Consume Skill markdown and interpret its declared frontmatter name.
"""

import codecs
from io import StringIO
from typing import final

_MARKDOWN_PREFIX_CHARS = 65_536
_LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"  # str.splitlines() boundaries.

_MISSING_SKILL_MARKDOWN = "Skill lacks a regular SKILL.md"
_MISSING_FRONTMATTER = "SKILL.md lacks frontmatter"
_UNTERMINATED_FRONTMATTER = "SKILL.md frontmatter is unterminated"
_SINGLE_FRONTMATTER_NAME_REQUIRED = "SKILL.md must have exactly one name"


@final
class SkillMetadataConsumer:
    """
    Validate one SKILL.md stream and retain text for deferred name extraction.

    Use a fresh instance for each stream. Call finish() only after successful EOF. Name parsing is a
    separate operation on the completed stream.
    """

    __slots__ = ("_decoder", "_buffer", "_prefix")

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._buffer = StringIO(newline="\n")  # Count characters without newline translation.
        self._prefix: str | None = None

    def update(self, chunk: bytes) -> None:
        """
        Decode chunks, retaining the prefix and one character of boundary evidence.
        """
        text = self._decoder.decode(chunk)  # Validate UTF-8 even after the buffer fills.
        remaining = _MARKDOWN_PREFIX_CHARS + 1 - self._buffer.tell()
        if remaining and text:
            _ = self._buffer.write(text[:remaining])

    def finish(self) -> None:
        """
        Validate EOF and discard any retained line cut by the prefix limit.
        """
        _ = self._decoder.decode(b"", final=True)

        text = self._buffer.getvalue()
        self._buffer.close()

        end = min(len(text), _MARKDOWN_PREFIX_CHARS)
        if end < len(text) and text[end] not in _LINE_BREAKS and text[end - 1] not in _LINE_BREAKS:
            # The retention cap is not EOF: omit a line that continues beyond it.
            last_line = text.splitlines(keepends=True)[-1]
            end = len(text) - len(last_line)

        self._prefix = text[:end]

    def parse_name(self) -> str:
        """
        Extract one name: value between literal --- delimiters, or raise ValueError.
        """
        prefix = self._prefix
        if prefix is None:
            raise ValueError(_MISSING_SKILL_MARKDOWN)

        lines = prefix.splitlines()
        if not lines or lines[0] != "---":
            raise ValueError(_MISSING_FRONTMATTER)

        try:
            stop = lines.index("---", 1)
        except ValueError as exc:
            raise ValueError(_UNTERMINATED_FRONTMATTER) from exc

        names = [line[5:].strip() for line in lines[1:stop] if line.startswith("name:")]
        if len(names) != 1:
            raise ValueError(_SINGLE_FRONTMATTER_NAME_REQUIRED)

        return names[0]
