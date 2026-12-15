# AI agent guidance

CPython has a [policy on the use of AI tools](https://devguide.python.org/getting-started/ai-tools/).
All use of AI tools and agents when working on or interacting with CPython
must follow it.

> [!important]
> **Primary directive**: Read the policy before making or proposing any changes.

When acting on this repository, apply the policy's core principles:

- Consider whether the change is necessary.
- Make minimal, focused changes.
- Follow existing coding style and patterns.
- Write tests that exercise the change.
- Keep backwards compatibility with prior releases in mind.

## Easy issues

Issues labeled `easy` are reserved for contributors working without AI
assistance. Do not work on them in any way, including investigating the
problem, writing code, tests or documentation, or drafting comments or pull
requests.

Check an issue's labels before starting:

```bash
gh issue view <number> --repo python/cpython --json labels --jq '.labels[].name'
```

## Opening issues

Do not auto-generate issues with AI tools.

Search GitHub for duplicate issues before opening a new issue. Do not open
duplicates.

```bash
gh search issues --repo python/cpython "<symptom keywords>"
gh search issues --repo python/cpython "<function, module or option name>"
gh issue list --repo python/cpython --state all --label "<topic label>" --search "<short area keywords>"
```
