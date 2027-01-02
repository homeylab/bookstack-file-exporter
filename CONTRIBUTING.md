# Contributing

## Development Tools

This project uses [uv](https://docs.astral.sh/uv/) and [Taskfile](https://taskfile.dev) for development. [`mise.toml`](mise.toml) pins their versions, and CI uses the same uv. The easiest way to get both is [mise](https://mise.jdx.dev/getting-started.html):

```bash
mise trust                       # allow this repo's mise.toml
mise install --locked task uv    # install both and check them against mise.lock
```

[Activate mise](https://mise.jdx.dev/getting-started.html#activate-mise) in your shell to put them on your `PATH`, or put `mise exec --` before a command, such as `mise exec -- task test`.

mise is optional. You can install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [task](https://taskfile.dev/docs/installation) yourself. uv must be at least the `required-version` in `pyproject.toml`.

To change a tool's version, edit `mise.toml`, run `mise lock` and commit both files. For uv, also change the image tag in the `Dockerfile`. Renovate does all of this for new releases.

## Running Tests

The `task` targets below wrap the underlying `uv run` commands (`task --list` shows them all). Sync dev dependencies, then run the suite:

```bash
task sync
task test
```

The pytest run includes coverage by default (configured in `pyproject.toml`). For an HTML coverage report:

```bash
task test:cov
open htmlcov/index.html
```

These use simulated servers. To test exports from a real BookStack, and deleting old archives from a real S3 server, which needs Docker:

```bash
task test:integration
```

It starts the [local BookStack and MinIO](#local-bookstack) if needed and leaves them running. CI runs it on every pull request that changes more than docs. If you changed the sample content, run `task dev:down` first.

Lint the package and tests:

```bash
task lint
```

Before opening a pull request, run all the checks together:

```bash
task ci
```

`task ci` needs no servers or local settings.

## Running Against BookStack

### Local BookStack

This needs Docker, but no settings:

```bash
task dev:up      # start BookStack with sample content, and MinIO
task dev         # export it, and upload the archive to MinIO
task dev:down    # remove both and their data
```

Exports go to `bkps/dev/`. The settings are in [`scripts/local/config.yml`](scripts/local/config.yml), and `task dev` ignores your own `config.yml` and `.env`.

To look at the content or change it, open <http://localhost:16875> and log in as `admin@admin.com` with the password `password`. Only your computer can reach the servers. If you use several Git worktrees, they all share these servers, so `task dev:down` in one removes them for the others too.

If you only need MinIO, `task minio:up` starts it and prints its address, login and bucket. `task minio:down` removes it.

### Your own BookStack

A run uses your real content. If `config.yml` has an `object_storage` section, it also uploads there and can delete old archives.

1. Copy `.env.example` to `.env` and set your BookStack API token.
2. Copy `examples/config.yml` to `config.yml` in the repo root and set `host`. Delete the `credentials` section, since the token comes from `.env`, and the `notifications` section unless you are testing notifications. The other options are described in [Configuration](docs/configuration.md).
3. Run `task run`, or `task run:docker` to build and run the Docker image. Exports go to `bkps/` by default.

Git and Docker builds ignore both files. `task run:docker` can't connect to the throwaway servers.

Git worktrees don't include ignored files. Keep both files in your main checkout and run `task worktree:setup` in each worktree to copy them there.

## Using AI tools

AI-assisted contributions are welcome, but human review is still required. Please read, understand and test your changes before opening a pull request, and be ready to explain them. A maintainer reviews every pull request before it is merged.

Guidance for coding agents is in `AGENTS.md`.
