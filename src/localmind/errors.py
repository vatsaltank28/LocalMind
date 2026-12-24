"""Exception types. Messages never include document content, only names, sizes and reasons."""

from __future__ import annotations


def install_command(extra: str) -> str:
    """The command that adds an optional extra.

    It names the repository because the PyPI project called "localmind" is unrelated to this one.
    """
    return f'pip install "localmind-vault[{extra}] @ git+https://github.com/vatsaltank28/LocalMind"'


class LocalMindError(Exception):
    """Base class for all LocalMind errors."""


class UnsupportedFileTypeError(LocalMindError):
    """The file's type is not supported by any extractor."""


class FileTooLargeError(LocalMindError):
    """The file exceeds a configured size limit."""


class CorruptFileError(LocalMindError):
    """The file could not be parsed (damaged, encrypted, or not what its extension claims)."""


class DependencyMissingError(LocalMindError):
    """An optional dependency needed for this operation is not installed."""
