"""LocalMind: local-first file extraction and knowledge vault for AI agents."""

from localmind.engine import extract_file
from localmind.errors import (
    CorruptFileError,
    DependencyMissingError,
    FileTooLargeError,
    LocalMindError,
    UnsupportedFileTypeError,
)
from localmind.limits import Limits
from localmind.models import ExtractionResult, Section, SourceRef

__version__ = "0.1.0.dev0"

__all__ = [
    "CorruptFileError",
    "DependencyMissingError",
    "ExtractionResult",
    "FileTooLargeError",
    "Limits",
    "LocalMindError",
    "Section",
    "SourceRef",
    "UnsupportedFileTypeError",
    "__version__",
    "extract_file",
]
