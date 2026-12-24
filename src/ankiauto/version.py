"""Product and compatibility version identifiers.

AnkiAuto is one product in one repository. CLI and Web are entry points into
the same v0.3.2 snapshot, so they share APP_VERSION. API and cache versions are
compatibility boundaries for stored data/protocols, not product releases.
"""

from __future__ import annotations

APP_VERSION = "0.3.2"
API_VERSION = 1
