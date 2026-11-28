# Contributing

Thanks for taking a look. Issues and pull requests are welcome.

## Set up

```bash
uv sync                    # with the FAR tool (needs ../abstain-rag)
uv sync --no-group far     # without it
```

## Before opening a pull request

```bash
uv run ruff check .
uv run pytest -q
uv run rfp-agent eval --no-far
```

All three must pass; CI runs the same commands.

## Ground rules

- **Do not edit eval cases to make a model pass.** If a case is wrong, open an issue that explains why.
- **Scores and refusals stay rule-based.** Changes to scoring weights need a reason in `scoring.py`.
- **No secrets in code, tests or fixtures.** Use `SAM_API_KEY` or the Keychain.
- Keep changes small and add a test for every behaviour change.
- Write commit messages in plain English: what changed and why.
