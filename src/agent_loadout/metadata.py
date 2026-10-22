"""Validate Skill metadata streams and parse retained frontmatter.

Each inspection uses a fresh single-use consumer.
"""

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
class MetadataConsumer:
    """Validate a complete UTF-8 stream and retain the selected Skill's text prefix."""

    __slots__ = ("_decoder", "_parts", "_remaining_chars", "_following_char", "_prefix")

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._parts: list[str] = []
        self._remaining_chars = _MARKDOWN_PREFIX_CHARS
        self._following_char: str | None = None
        self._prefix: str | None = None

    def update(self, chunk: bytes) -> None:
        # Retaining no more text must not skip UTF-8 validation.
        text = self._decoder.decode(chunk)

        if not self._remaining_chars:
            if self._following_char is None and text:
                self._following_char = text[0]

            return

        prefix = text[: self._remaining_chars]
        self._parts.append(prefix)
        self._remaining_chars -= len(prefix)

        if len(prefix) < len(text):
            self._following_char = text[len(prefix)]

    def finish(self) -> None:
        """Validate EOF and publish only complete retained lines or a true EOF line."""
        _ = self._decoder.decode(b"", final=True)

        prefix = "".join(self._parts)
        if (
            self._following_char is not None
            and self._following_char not in _LINE_BREAKS
            and prefix[-1] not in _LINE_BREAKS
        ):
            # The retention cap is not EOF: omit a line that continues beyond it.
            last_line = prefix.splitlines(keepends=True)[-1]
            prefix = prefix[: -len(last_line)]

        self._prefix = prefix
        self._parts.clear()

    @property
    def prefix(self) -> str | None:
        """Return None until successful EOF, including when no regular file was selected."""
        return self._prefix


def parse_skill_name(prefix: str | None) -> str:
    """Extract one declared Skill name or refuse missing metadata or malformed frontmatter."""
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
