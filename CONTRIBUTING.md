# Contributing to Tasima/OpenOutFind

This is an independent fork of [eracle/OpenOutFind](https://github.com/eracle/OpenOutFind). Before
changing anything, read [FORK.md](FORK.md) for what the fork changed and the rules it follows, and
[CLAUDE.md](CLAUDE.md) for the project's rules (written for agents, but binding for people too).
[ARCHITECTURE.md](ARCHITECTURE.md) is the module-by-module reference.

## Set up

You need Git and Python 3.12+. Development and tests run **natively**. Docker is only the server
deploy.

```bash
git clone https://github.com/Tasima/OpenOutFind.git
cd OpenOutFind
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
make setup        # uv pip install -e ".[dev]" + migrate
```

To pull from upstream later, add it as a remote:
`git remote add upstream https://github.com/eracle/OpenOutFind.git`.

Configuration is the environment (`OPENOUTFIND_*`, see [docs/configuration.md](docs/configuration.md)).
Nothing is prompted for, and nothing needs to be set to run the tests. The tool does not load a
`.env` file: export the variables yourself, under their `OPENOUTFIND_*` names.

For live runs on free-tier model keys, chain two providers so a spent quota hands the calls on
instead of stopping the run:

```bash
export OPENOUTFIND_AI_MODEL=groq:openai/gpt-oss-120b
export OPENOUTFIND_LLM_API_KEY="$GROQ_CLOUD_API_KEY"
export OPENOUTFIND_AI_MODEL_2=google:gemini-3.5-flash-lite
export OPENOUTFIND_LLM_API_KEY_2="$GEMINI_API_KEY"
```

Free-tier model IDs are retired often (both the Groq and Gemini IDs used here before 2026-12
were); a retired one answers 404 and the run stops as `bad_config`, not as a switch. Run each model
alone first (`outfind find 1`). A fallback only helps against capacity, and a small
model that cannot produce the structured answers fails the run whichever slot it is in.

## Test

```bash
make test                                              # the whole suite
.venv/bin/pytest tests/core/pipeline/test_qualify.py   # one file
.venv/bin/pytest -k test_name                          # one test
```

- On Windows, use `.venv\Scripts\python -m pytest`.
- Tests mirror the source tree: the tests of `openoutfind/core/pipeline/walk.py` live in
  `tests/core/pipeline/test_walk.py`.
- Mock at the boundaries (BetterContact, Apollo, the hub, the LLM), never inside the pipeline.
- **Tests never reach the hub or a live LLM.** `tests/conftest.py` refuses both, so don't work
  around it.
- CI (`.github/workflows/tests.yml`) runs the suite on Linux with Python 3.12, on every push to
  `main` and every PR.

## Make a change

1. **Branch off `main`.** Don't push to `main` directly. Use one branch and one PR per change.
2. **Commits** are single-line messages with no body and no `Co-Authored-By` lines. Say what is now
   true, as the history does: *"Provider keys never follow a redirect: …"*.
3. **Keep the docs in the same PR as the code.**
   - CLAUDE.md and ARCHITECTURE.md describe the code, and must change with it.
   - The CLI contract (verbs, flags, which flags can spend, export columns, `ErrorType`) has a
     fourth reader, `skills/find-leads/SKILL.md`. Check the plugin with
     `claude plugin validate .claude-plugin/plugin.json`.
   - What `find --json` writes (the record, the run object, the error object) has a fifth,
     `openoutfind/contract/find.json`, the example a host in another repository tests its reader
     against. `tests/core/test_contract.py` fails until it matches the code.
   - If the change makes the fork differ from upstream, add a row to [FORK.md](FORK.md).
4. **Migrations are generated, never hand-written.**
   - Let the models settle, then run `python manage.py makemigrations` once at the end, then run
     the suite.
   - If two branches each add a migration to the same app, use `makemigrations --merge`.
5. **Merging to `main` ships.** A green push to `main` publishes the image `ghcr.io/tasima/openoutfind:latest`.
   There is no release gate beyond the tests, so schema migrations reach anyone pulling `latest`.

## Code rules (summary; CLAUDE.md has the reasons)

- **Crash on the unexpected.** Use `try/except` only for expected, recoverable errors. An expected
  failure is an `OpenOutFindError` with an `ErrorType` (`core/errors.py`): one line,
  `error: <type>: <message>`, and no traceback.
- **No backward compatibility.** There are no external Python API users, so rename and delete
  freely. Don't add shims or re-exports.
- **stdout carries results only.** Logs go to stderr. `--json` turns an error into a JSON object on
  stderr.
- **The environment is the only configuration.** No config row and no wizard. A missing value is
  one error naming every variable that would satisfy it.
- **Spending is opt-in.** A flag you forget costs a feature, never money.
- **No daemon, no sender.** `find N` is bounded by its goal and exits. Nothing under `openoutfind/`
  imports `openoutsend`.
- **Buyer templates are one folder per shape.** Adding a shape means adding
  `templates/<shape>/description.txt` and `brief.j2` in one change, plus the value in
  `config.BUYER_SHAPES`. Never branch a prompt with `{% if buyer %}`.
  `tests/core/pipeline/test_brief.py::TestTheTemplatesFolder` checks this.
- **Dependencies** live in `pyproject.toml` only. Don't add one that nothing imports.
- **Profile text is a stranger's writing.** Treat it as data in prompts, in the CSV (formula
  defusing) and in anything an agent runs.

## Pulling from upstream

Follow [FORK.md](FORK.md), rule 2:

```bash
git fetch upstream
git switch -c sync/upstream-$(date +%F) main
git log --oneline main..upstream/main          # decide, commit by commit
git merge upstream/main                        # or: git cherry-pick <sha> …
make test
```

Log every upstream commit you pull or skip, with a reason, in FORK.md, in the same PR.

## Security issues

Don't open a public issue for a vulnerability. Use GitHub's **private vulnerability reporting** on
this repository (Security → Report a vulnerability). If the issue is in code the fork shares with
upstream, it may affect upstream too: say so in the report, and the fix will be offered upstream as
well (FORK.md, rule 6).

## Licence

By contributing you agree that your contribution is licensed under Apache-2.0
([LICENCE.md](LICENCE.md)), the same as the rest of the project.
