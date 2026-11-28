# Security

## Secrets

- The SAM.gov API key is read at runtime from `SAM_API_KEY` or the macOS Keychain. It is never written to
  disk, logged, or committed. `.env` files are ignored by git.
- Company profiles can hold business details. Keep real ones outside the repo and point `RFP_PROFILE_DIR` at
  their folder; the tools refuse to read profiles from anywhere else.

## Tool inputs

The MCP tools check every input (types, ranges, allowed profile folders) before running, so an assistant
cannot use them to read arbitrary files or request unbounded data.

## Reporting a problem

Please report security issues privately through GitHub's
[private vulnerability reporting](https://github.com/gss-18/rfp-agent/security/advisories/new), not in a
public issue.
