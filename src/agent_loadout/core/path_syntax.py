"""
Parse canonical POSIX path syntax without resolving or inspecting filesystem entries.
"""

from pathlib import PurePosixPath


def parse_absolute(value: str) -> PurePosixPath | None:
    """
    Accept a normalised absolute path, including literal POSIX backslashes.
    """
    path = PurePosixPath(value)
    if (
        not path.is_absolute()
        or value.startswith("//")
        or ".." in path.parts
        or "\x00" in value
        or str(path) != value
    ):
        return None

    return path


def parse_relative(value: str) -> PurePosixPath | None:
    """
    Accept a normalised relative path, including '.', but never a backslash.
    """
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in value
        or "\x00" in value
        or str(path) != value
    ):
        return None

    return path
