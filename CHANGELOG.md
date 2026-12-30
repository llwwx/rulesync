# Changelog

## Unreleased

- Added `rulesync sync --protect-edits` and `run_sync(..., protect_edits=True)`. Preflight blocks the selected batch if a generated file has local edits or its wrapper needs review.
- Preserved ordinary source refreshes, UTF-8 BOM and line-ending repairs, and the fast path for unchanged files. The new policy is incompatible with `--force`.
- Updated `check --diff` diagnostics to identify edited target bodies even after the source changes. Malformed long marker versions no longer trigger an integer conversion error.
