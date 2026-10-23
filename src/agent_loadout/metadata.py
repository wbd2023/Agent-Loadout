"""Consume Skill markdown and interpret its declared frontmatter name."""

import codecs
from typing import final

_MARKDOWN_PREFIX_CHARS = 65_536
# Single-character boundaries recognised by str.splitlines().
_LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"

_MISSING_SKILL_MARKDOWN = "Skill lacks a regular SKILL.md"
_MISSING_FRONTMATTER = "SKILL.md lacks frontmatter"
_UNTERMINATED_FRONTMATTER = "SKILL.md frontmatter is unterminated"
_SINGLE_FRONTMATTER_NAME_REQUIRED = "SKILL.md must have exactly one name"


@final
class SkillMetadataConsumer:
    """
    Validate one SKILL.md stream and retain text for deferred name extraction.

    Use a fresh instance for each stream. Call finish() only after successful EOF.
    Name parsing is a separate operation on the completed stream.
    """

    __slots__ = (
        "_decoder",
        "_prefix_parts",
        "_remaining_prefix_chars",
        "_first_char_after_prefix",
        "_prefix",
    )

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._prefix_parts: list[str] = []
        self._remaining_prefix_chars = _MARKDOWN_PREFIX_CHARS
        self._first_char_after_prefix: str | None = None
        self._prefix: str | None = None

    def update(self, chunk: bytes) -> None:
        """Decode the next byte chunk, retaining only the available text prefix."""
        # Keep validating UTF-8 after the retained prefix is full.
        text = self._decoder.decode(chunk)
        retained = text[: self._remaining_prefix_chars]
        if retained:
            self._prefix_parts.append(retained)
            self._remaining_prefix_chars -= len(retained)

        if self._first_char_after_prefix is None and len(retained) < len(text):
            self._first_char_after_prefix = text[len(retained)]

    def finish(self) -> None:
        """Validate EOF and discard any retained line cut by the prefix limit."""
        _ = self._decoder.decode(b"", final=True)

        prefix = "".join(self._prefix_parts)
        if (
            self._first_char_after_prefix is not None
            and self._first_char_after_prefix not in _LINE_BREAKS
            and prefix[-1] not in _LINE_BREAKS
        ):
            # The retention cap is not EOF: omit a line that continues beyond it.
            last_line = prefix.splitlines(keepends=True)[-1]
            prefix = prefix[: -len(last_line)]

        self._prefix = prefix
        self._prefix_parts.clear()

    def parse_name(self) -> str:
        """Extract one name: value between literal --- delimiters, or raise ValueError."""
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
