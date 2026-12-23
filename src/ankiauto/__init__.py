"""ankiauto — notes to Anki cards, with one profile per subject."""

from .version import API_VERSION, CLI_VERSION, CORE_VERSION, WEB_VERSION

# Kept for package/User-Agent compatibility; the shared engine is the core.
__version__ = CORE_VERSION

__all__ = ["API_VERSION", "CLI_VERSION", "CORE_VERSION", "WEB_VERSION", "__version__"]

from .models import Card, Chunk  # noqa: F401
