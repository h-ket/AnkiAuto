"""User-facing product versions and compatibility identifiers.

CLI and Web have independent version lines even while this repository ships
them together. Core is the shared engine they both use; API and cache versions
identify compatibility boundaries and are not product release numbers.
"""

from __future__ import annotations

CORE_VERSION = "0.2.0"
CLI_VERSION = "0.2.0"
WEB_VERSION = "0.2.0"
API_VERSION = 1
