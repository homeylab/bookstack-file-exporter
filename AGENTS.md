# bookstack-file-exporter

A Python CLI that exports [BookStack](https://github.com/BookStackApp/BookStack) content to local archives and S3-compatible storage. It ships as a PyPI package and a Docker image. In `bookstack_file_exporter/`, `exporter/` fetches and filters content, and `archiver/` writes archives, uploads them and prunes old ones.

## Commands

Tasks are in `Taskfile.yml` ([go-task](https://taskfile.dev)); run `task --list` for all of them.

- **Full check:** `task ci` checks `uv.lock`, then runs `task lint` and `task test`. Run it before pushing. `task lint` fails on any message. Fix the code rather than disabling a check; if a disable is really needed, keep it narrow and say why.
- **Tools:** `mise.toml` pins `task` and `uv`, here and in CI. Setup is in `CONTRIBUTING.md`.
- **Real servers:** `task test:integration` exports from the local BookStack and checks the archive, and checks which archives `keep_last` deletes from the local MinIO. It needs Docker, and CI runs it on every pull request that changes more than docs. Run it when you change how the exporter calls BookStack or S3, or writes archives.
- **Single test:** `uv run pytest tests/unit/test_filter.py -k test_name`
- **Python:** use `uv run python`. The system Python doesn't have the dependencies. Local checks run on one Python version, but the code must work on every version CI tests (3.11.5 and up).
- **Live run:** `task dev:up`, then `task dev`. This exports sample content from a throwaway BookStack and uploads it to a throwaway MinIO, both on this computer. `task dev:down` removes them. All worktrees on a computer use the same two servers, so check that no other session is using them first.
- **Your own BookStack:** `task run`, or `task run:docker` for the Docker image. Both need `.env` and `config.yml`, described in `CONTRIBUTING.md`. **Check `config.yml` for `object_storage` first: a run uploads to that bucket and can delete old archives there.**

In a git worktree, run `task worktree:setup` to copy `.env` and `config.yml` from the main checkout. Only `task run` and `task run:docker` need them. If there are none to copy, use `task dev` instead. Never print the values in `.env`.

## Comments

Comment only what the code can't show: reasons, limits and library quirks. Say what would break and what could change it, rather than "don't change this". Don't explain Python or repeat the code.

## Config options

When you add or change an option, update `docs/configuration.md` and `examples/config.yml` too.

## Commits and pull requests

Use [Conventional Commits](https://www.conventionalcommits.org/). The commit type decides the release version. Don't edit `CHANGELOG.md` or version numbers by hand; release-please does that. Read `CONTRIBUTING.md` before opening a pull request.
