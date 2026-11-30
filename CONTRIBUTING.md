# Contributing

Bug reports, focused improvements, and reproducible parser cases are welcome.

## Protect private transcript data

Do not attach raw Antigravity transcripts, `blackbox.json`, private prompts, local paths, credentials, or unredacted failure traces to a public issue or pull request. Reduce a reproduction to the smallest synthetic JSONL fixture that demonstrates the behavior.

## Report a problem

Include:

- Blackbox version or commit;
- Antigravity version and surface (App, CLI, or IDE);
- operating system and Python version;
- expected and observed behavior; and
- a synthetic or thoroughly redacted reproduction when possible.

## Submit a change

Keep changes focused. Run the repository's unit tests and Antigravity plugin validation before opening a pull request:

```bash
python -m unittest discover -s tests -v
agy plugin validate --strict .
```
