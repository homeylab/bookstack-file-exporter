# Contributing

## Running Tests

This project uses [uv](https://docs.astral.sh/uv/) and [Taskfile](https://taskfile.dev) for development — the `task` targets below wrap the underlying `uv run` commands (`task --list` shows them all). Sync dev dependencies, then run the suite:

```bash
task sync
task test
```

The pytest run includes coverage by default (configured in `pyproject.toml`). For an HTML coverage report:

```bash
task test:cov
open htmlcov/index.html
```

Run only unit tests (skip integration):

```bash
task test:unit
```

Run only integration tests:

```bash
task test:integration
```

Lint the package and tests:

```bash
task lint
```

Tests and lint need no BookStack instance or local settings.

## Running Against BookStack

To try a change against a real BookStack instance:

1. Copy `.env.example` to `.env` and set your BookStack API token.
2. Copy `examples/config.yml` to `config.yml` in the repo root and set `host`. Delete the `credentials` section, since the token comes from `.env`, and the `notifications` section unless you are testing notifications. The other options are described in [Configuration](docs/configuration.md).
3. Run `task run:local`. Exports go to `bkps/` by default.

Git and Docker builds ignore both files. To test uploads, `task minio:up` starts a throwaway MinIO and prints its address, login and bucket.

Git worktrees don't include ignored files. Keep both files in your main checkout and run `task worktree:setup` in each worktree to copy them there.

## Using AI tools

AI-assisted contributions are welcome, but human review is still required. Please read, understand and test your changes before opening a pull request, and be ready to explain them. A maintainer reviews every pull request before it is merged.

Guidance for coding agents is in `AGENTS.md`.
