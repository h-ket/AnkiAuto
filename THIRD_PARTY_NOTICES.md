# Third-party notices

AnkiAuto's own code is licensed under the MIT License; see `LICENSE`.

## Bundled: pypdf 7.2.0

- Project: [py-pdf/pypdf](https://github.com/py-pdf/pypdf)
- Location: `vendor/pypdf/`
- License: BSD-3-Clause
- Full license text: `vendor/pypdf/LICENSE`

Only the subset needed for local PDF text extraction is vendored. The project's
license notice is reproduced with the bundled files.

## Optional tools (not bundled)

`markitdown`, `genanki`, and `pytest` are optional extras listed in
`pyproject.toml`. They are not shipped in this repository or required for the
single-file `.apkg` exporter. If installed separately, their own licenses apply.
