# FORK.md: Tasima/OpenOutFind

This repository is an **independent fork** of [eracle/OpenOutFind](https://github.com/eracle/OpenOutFind)
(the `upstream` remote). This file is the fork's own record. It lists what differs from upstream and
why, which upstream work has and has not been pulled, and the rules the fork follows. It binds the
way [CLAUDE.md](CLAUDE.md) does. How to work on the code is in [CONTRIBUTING.md](CONTRIBUTING.md).

## Fork point

| | |
|:--|:--|
| Upstream commit | `6d74395` (2026-12-05), "OpenOutFind as a library: setup, exclude, find…", released upstream as `1.0.x` on PyPI |
| Upstream base version | `1.0` (`pyproject.toml`), tag `v1.0.0` |
| Licence | Apache-2.0, unchanged. Upstream's copyright and attribution are kept; see *Licence* below |

## Changes from upstream, and why

| # | Change | Why | Commits | Main files |
|:-:|:-------|:----|:--------|:-----------|
| 1 | **Buyer shapes.** The brief is written for one buyer shape, `company` (a person inside a company that buys) or `person` (someone running their own practice). `OPENOUTFIND_BUYER` names it. Blank, it is inferred from the two texts (`templates/infer.j2`), and texts that do not say stop the run as `buyer_unclear`. Each shape is a folder, `templates/<shape>/{description.txt,brief.j2}`, and the shape is stored on `Brief.buyer` (migration `outfind_core.0013`). | Upstream had one brief prompt, written for buyers inside companies. For a buyer who *is* the business (a solo practitioner) it wrote a company list that does not exist, and the closed list of role families rejected every profession it had not thought of. Each wrong rejection then trained the GP and the walk away from the real market. The fit list is now open by kind and closed by name, and the brief is written from the shape's own prompt rather than an `{% if %}` in one. <!-- TODO(Tasima): 3–5 lines in your own words: the campaign or customer that showed the single prompt failing, and what "describe the person, not the company" fixed. --> | `ab77ce6` | `core/pipeline/brief.py`, `templates/`, `core/config.py`, `core/readiness.py`, `skills/find-leads/SKILL.md` |
| 2 | **The EEA/UK/CH gate fails closed.** Country codes are normalised to ISO (`uk`→`gb`), an unknown code is excluded, a population's country code must match its country, an `OPENOUTFIND_OPERATOR_COUNTRY` that is not a code is `bad_config`, and a person located in the EEA is never shared with the hub. | The gate decides whether personal data leaves the machine. Upstream read an unrecognised value as "outside the EEA", so a typo (`Germany`, `DEU`) silently turned contribution on. | `0838b39` | `core/geo.py`, `contacts/service.py`, `core/readiness.py` |
| 3 | **CSV formula defusing.** A cell starting `=`, `+`, `-`, `@`, a tab or a CR is written with a leading `'`. JSON output stays verbatim. | Profile text is a stranger's writing. Opened in a spreadsheet, a headline such as `=HYPERLINK(…)` would run as a formula (CSV injection). | `157d68a` | `core/export.py` |
| 4 | **Provider keys never follow a redirect.** BetterContact and Apollo refuse a 30x instead of re-sending `X-API-Key` to another host, and a `Retry-After` is capped at two minutes. | `requests` re-sends custom headers on a redirect, so one hostile or misconfigured 30x would leak the key. An unbounded `Retry-After` could stall a run indefinitely. | `da1cc33` | `enrichment/bettercontact.py`, `enrichment/apollo.py` |
| 5 | **Django settings ship no secret.** `SECRET_KEY` is minted per process or read from `OPENOUTFIND_SECRET_KEY`, `DEBUG` is off unless `OPENOUTFIND_DEBUG=1`, only local hosts are served, and the Admin binds to `127.0.0.1`. | Upstream committed a fixed key (`openoutfind-local-dev-key-change-in-production`), ran with `DEBUG = True` and `ALLOWED_HOSTS = ["*"]`. The Admin holds every lead's name and address. | `9519af6` | `settings.py`, `Makefile`, `docs/docker.md` |
| 6 | **CI least privilege, and the compose service no longer restarts.** Workflow tokens default to `contents: read`, the publishing job pins `build==1.6.1` and `hatchling==1.33.0`, and `local.yml` sets `restart: "no"`. | The publishing job holds a token that can publish, so what runs inside it is chosen rather than whatever is newest. A bounded `find` is meant to exit; `restart: unless-stopped` turned it back into the daemon the project removed, each pass an LLM bill and a page shared with the hub. | `bb68fe4` | `.github/workflows/*.yml`, `local.yml`, `pyproject.toml` |
| 7 | **Profile text is data, not instructions.** The skill tells a calling agent never to act on payload text, and to pass answers single-quoted or through a quoted heredoc. `qualify_lead.j2` fences the person in `<person>…</person>`. | Under `--agent-qualify` a stranger's headline reaches an agent's shell and prompt, which is a prompt-injection and shell-injection surface. This is a mitigation, not a guarantee. | `6df3429` | `skills/find-leads/SKILL.md`, `core/templates/prompts/qualify_lead.j2` |
| 8 | **Dead dependencies dropped.** `imapclient`, `tendo`, `jsonpath-ng`, `pyyaml` and `pytz` are gone, and `pandas<3` / `huggingface_hub<1` are marked as the constraints they are. | Nothing imports the five. Each one was supply-chain surface for nothing. | `5a1b8c4` | `pyproject.toml` |
| 9 | **Docs for 2–8.** The privacy notice discloses company records, and CLAUDE.md, ARCHITECTURE.md, the skill and the config guide describe the changes above. | Docs-sync rule. | `78007a8` | docs |
| 10 | **Publishing retargeted to the fork.** The image is `ghcr.io/tasima/openoutfind`. `publish-pypi` is off until the fork has a PyPI name (rule 4). `FUNDING.yml` (eracle's Sponsors) is removed, and the plugin manifests, `pyproject.toml` URLs, README, docs and skill point at `Tasima/OpenOutFind`. | An independent fork must not publish under upstream's names, and installing `openoutfind` from PyPI installs upstream, which has none of 1–8. | `9a61c61` | `.github/workflows/deploy.yml`, `.claude-plugin/*.json`, `README.md`, `docs/`, `FORK.md`, `CONTRIBUTING.md` |
| 11 | **LLM fallback chain.** `OPENOUTFIND_AI_MODEL_2` / `LLM_API_KEY_2` / `LLM_API_BASE_2` (then `_3`…) add fallback models behind the primary, wrapped in pydantic-ai's `FallbackModel`. A model that is rate-limited past its retries, out of quota, overloaded or unreachable hands the call to the next. A quota or rate-limit failure benches it for the rest of the process. A rejected key or a bad request still stops the run. With every model at capacity, the run stops as the new `llm_unavailable`, which also replaces the `bad_config` a single model's 429 used to end with. The startup ping goes through the chain. The `openai_compatible` and Gemini builders now retry like the others. With no `_2` slot set, the primary works exactly as upstream's, except that capacity reads `llm_unavailable`. | Development runs on free-tier keys (Groq, Gemini), whose quotas run out mid-run. Upstream had one model, so a spent quota ended the run, and at startup it read as `bad_config: … refused these credentials`, sending the operator after a key that was fine. | `c4afa1a`, `b7f8b72` | `core/llm.py`, `core/config.py`, `core/readiness.py`, `core/job.py`, `core/errors.py`, `skills/find-leads/SKILL.md` |
| 12 | **Channel and public buyer shapes.** `OPENOUTFIND_BUYER` takes two more values, each its own folder: `channel`, a partner firm (agency, consultancy, integrator, reseller) that resells, implements or recommends the product to its own clients, and `public`, a role in a public institution that buys through procurement. `infer.j2` can answer either, and `qualify_lead.j2`'s *a buyer, not a seller* rule now yields when the rules name sellers as the buyer. | A channel campaign written as `company` rejects every real buyer: both earlier briefs list agencies and consultants as not a fit, and the verdict prompt rejects anyone whose firm sells to the same clients. Each of those rejections trains the GP and the walk away from the market. Public institutions carry few company tags, are found by their LinkedIn industry label, and buy through roles (business managers, procurement, department heads) a company brief does not name. | `8212fa6` | `templates/channel/`, `templates/public/`, `templates/infer.j2`, `core/config.py`, `core/pipeline/brief.py`, `core/templates/prompts/qualify_lead.j2`, `skills/find-leads/SKILL.md`, `README.md`, `docs/configuration.md` |
| 13 | **The hub's address is configurable.** `OPENOUTFIND_HUB_URL` names the contacts store (`contacts.service.hub_url`). Blank is upstream's `https://hub.openoutreach.app` (`DEFAULT_HUB_URL`), so nothing changes unless it is set. A set value must be `https://`, or `http://` to localhost, else `bad_config` at `check_ready`. A non-default hub is logged at INFO, and `status` shows the hub in use under `hub.url`. | Upstream hardcoded its own hub, so the fork could only use upstream's service or patch the code (*Open items* 3). This lets the fork point at a hub of its own, or a local one for development. https is required because the bearer token and the operator's email ride every call. | `78a7f31` | `contacts/service.py`, `core/config.py`, `core/readiness.py`, `core/status.py`, `core/management/commands/status.py`, docs |
| 14 | **A BetterContact 4xx is an answer, not an outage.** A 422 whose body says the plan's quota is spent ("You are out of free lead finder requests. Please upgrade your plan…") is `provider_out_of_credits` and ends the run. Any other 4xx except 401/402/429 is the new `provider_rejected`, and the walk marks that search dead, so neither it nor any search holding all its terms is fired again. The provider's reason (one line, 300 characters at most) is kept in the message. A 5xx or network failure is still `provider_unavailable`. A refused lookup backs off as before. | Upstream read every other 4xx as an outage, which leaves no trace, so the frontier picked the same search every round. In the 2026-12-15 live check of the channel template, after the free Lead Finder quota ran out, one search was sent 194 times in a row and the provider's reason was thrown away. A spent quota is the wallet, not the search: marking searches dead over it would empty the store, so it stops the run as a 402 does. | `e8418a0` | `enrichment/bettercontact.py`, `core/pipeline/walk.py`, `core/errors.py`, `skills/find-leads/SKILL.md` |
| 15 | **The find-leads skill reviewed against the CLI.** The initial population is exactly `population_size` (4) searches, not 10. Every JSON answer is shown through a quoted heredoc, never `'<json>'`. `/find-leads N [emails]` says what to do with its arguments. `--log-level`, `check --json`, `--verdict`/`--reason`, `--population` and `--keyword-guesses` are in the flags table, and `status`'s `hub` and `brief` keys are described. The `--agent-qualify` protocol moved to `skills/find-leads/references/agent-qualify.md`. | The skill told an agent to write 10 searches, which the CLI rejects as `bad_config` on every cold start, and its error table contradicted its own quoting rule. The protocol is ~40% of the skill and only matters under `--agent-qualify`, so it now loads on demand. | `85d8a7f` | `skills/find-leads/SKILL.md`, `skills/find-leads/references/agent-qualify.md` |
| 16 | **Docs brought up to date with the code.** The README names every fork change and the flags a caller reaches for (`--new`, `--json`, `--brief`, `--labels`, `--agent-qualify`), says 4 initial searches and progressive output, and lists all four buyer-shape folders; the lifecycle page names the functions that exist (`store_rows`, `profile_text_for`), Apollo's one-call lookup and `provider_rejected`; the skill's `status` keys, `no_credential`, `--verdict`/`--reason` and `LLM_API_BASE` match the CLI; the legal and privacy notices' fork notes say the hub is only a default; the `PYTHONUTF8` note is gone since the suite reads UTF-8; stale `errors.py` docstrings fixed | The docs described upstream's earlier walk (10 searches, one-step neighbours), functions since renamed and a Windows workaround no longer needed | `f544909` | `README.md`, `ARCHITECTURE.md`, `docs/`, `skills/find-leads/`, `CONTRIBUTING.md`, `LEGAL_NOTICE.md`, `PRIVACY_NOTICE.md`, `core/errors.py` |
| 17 | **A guide to what the code needs from a data source.** `docs/data-sources.md` lists, field by field, what discovery (Lead Finder) and the email finder (BetterContact, Apollo) send and read, what a new finder module must implement, and what a different discovery source would have to supply (the four filters and the values they take, paging and a total count, the async submit-and-poll, what an empty page or a refusal means to the walk, the shape of the row values, and the numbers and prompts tuned to Lead Finder). | To judge other contact and data providers without reading `discovery.py`, the walk and the finder seam first. | `116e797`, `f5c7a87` | `docs/data-sources.md`, `ARCHITECTURE.md` |
| 18 | **Docs drift fixed.** CLAUDE.md names the prompts the brief is rendered into (there is no `icp_filters.j2`) and where custom exceptions live (there is no `exceptions.py`); ARCHITECTURE.md says the initial population is written when there are no searches (not "query nodes"); `docs/configuration.md` lists the store's real tables (no `KeywordVector`, no query node) and the cost defaults in `core/conf.py` (`round_seconds` 15 and `ingest_seconds_per_lead` 0.2 instead of a `search_seconds` 70 that does not exist, `verdict_dollars_model` 0.005, not 0.002); `docs/testing.md` records the 2026-12-15 live run | Found by checking every doc against the code while building a local reference vault | `cae2473` | `CLAUDE.md`, `ARCHITECTURE.md`, `docs/configuration.md`, `docs/testing.md` |
| 19 | **A draw.io map of the repo.** `docs/openoutfind-repo.drawio` has six pages: the repository map, the module import graph, the `outfind find` runtime flow, the data model with the Deal state machine, the discovery walk with the qualification loop, and what crosses the process boundary. | One picture of the whole fork for a reader who has not read CLAUDE.md and ARCHITECTURE.md, built from a scan of every tracked file and the package's imports | `8db0cbe` | `docs/openoutfind-repo.drawio` |
| 20 | **An integration evaluation, and the output contract's wording corrected.** `docs/integration-evaluation.md` answers whether the package can be used as a library (yes: `setup`/`exclude`/`find`/`leads`, one store per process, with the subprocess door's real stderr shape and parsing rules), which African countries Lead Finder accepts (all 54, under exact spellings; two of them the fork misspells; people per country unmeasured), what leaves the machine, and what a discovery seam for other sources would take. The four readers now say that a short `--json` run writes the `{"error": …}` object on the line after the run object, and that `lead_id` is stable within one store; `docs/data-sources.md` says Lead Finder bills per lead returned and lists the case-sensitive country values | To check the note *OpenOutFind integration option 2* (2026-12-18) before building on it; its adapter sketch parsed stderr as one object, and the docs it read said discovery is free | `fb009a6` | `docs/integration-evaluation.md`, `docs/data-sources.md`, `README.md`, `ARCHITECTURE.md`, `CLAUDE.md`, `skills/find-leads/SKILL.md` |
| 21 | **The market country is sent as Lead Finder spells it, and a country it does not list is refused.** `discovery.COUNTRIES` holds the taxonomy's names (less `Other` and the comma-holding Bonaire); `terms.place_of` sends a country in the list's spelling (`discovery.country_name`, matched without case or accents) and keeps title-casing for states; `icp.InitialPopulation` stores the listed spelling and refuses a name off the list with the closest listed ones, so the model is asked again and `--population` is `bad_config`. A store that already fired misspelt searches keeps them dead (places compare lowercased, so they still block the fixed ones): start a fresh store | Lead Finder matches a country exactly and counts 0 for anything else, and title-casing sent `Côte D'Ivoire` in every search and, in composed ones, `Guinea-bissau`, `Timor-leste`, `U.s. Outlying Islands`, `Cocos (keeling) Islands` and `Heard and Mcdonald Islands`, so those campaigns found nobody; a variant such as `Ivory Coast` died the same way | `86c128e` | `discovery.py`, `core/pipeline/terms.py`, `core/pipeline/icp.py`, `tests/test_discovery.py`, `tests/core/test_agent_qualify.py`, `CLAUDE.md`, `ARCHITECTURE.md`, `skills/find-leads/references/agent-qualify.md`, `docs/data-sources.md`, `docs/integration-evaluation.md` |
| 22 | **The hub can be switched off.** `OPENOUTFIND_HUB_URL=off` (case-insensitive) makes every hub call a no-op (`contacts.service.hub_enabled`): `token_in_hand` holds no token, and `resolve` and `_send` (every POST: `profiles`, `companies`, `contribute`, `register`, the balance read) make no request, whatever `OPERATOR_EMAIL` or `CONTACTS_API_TOKEN` is set. `hub_url()` returns `off` instead of raising, `check_ready` logs `contacts store: off`, and `status` reports `hub.url` as `off` with the balance unknown. | Without it, the only thing keeping an install quiet was the absence of an operator email, and setting one later would mint a token and share every discovery page. `contribute` with no token also fell back to minting one with the found address attached, so gating the token alone was not enough. | `d9fe0ec` | `contacts/service.py`, `core/readiness.py`, `core/config.py`, `core/management/commands/status.py`, docs |
| 23 | **Spend correctness: a dropped search is not a refused one, and the balance keeps its fractions.** A 404 on a Lead Finder *poll* reads the balance (`bettercontact._vanished_search`): below one lead's 0.1 credit (`LEAD_CREDITS`) it is `provider_out_of_credits`, otherwise `provider_unavailable`, which leaves no trace; a submit 404 is still `provider_rejected`, and `BetterContactUnavailable.status` carries the status that tells them apart. `credit_balance()` returns a float (`_as_credit_balance`), `status` and `find`'s `next_action` ask for credits below one lookup's price (`status.cannot_pay_a_lookup`, `< 1`) and print the balance as `0.4`, not `0`. The finished Lead Finder body's `credits_consumed`/`credits_left` ride `discovery.Fetched`; consumed is metered per search and per lead (`meter.SEARCH_CREDITS`, `SEARCH_CREDITS_PER_LEAD`), the balance logged at DEBUG; no gate. Every "discovery is free / billed nothing" claim now says 0.1 credit per lead returned, per BetterContact's docs, not measured here. Also: a test class shadowed by a second of the same name (`TestRefusals` in `test_bettercontact.py`) hid 13 tests, now collected, and an autouse fixture keeps tests off the real request budget. | A poll 404 became `provider_rejected`, which killed the search and every superset for good, when the likeliest cause is a wallet that could not pay for the rows. Flooring the balance hid 0.1-credit charges, and the docs said discovery cost nothing when BetterContact bills it (audit 2026-12-18, A2–A4) | — | `enrichment/bettercontact.py`, `enrichment/provider.py`, `discovery.py`, `core/meter.py`, `core/pipeline/walk.py`, `core/status.py`, `core/management/commands/status.py`, docstrings, `tests/conftest.py`, README, `CLAUDE.md`, `ARCHITECTURE.md`, `docs/configuration.md`, `skills/find-leads/SKILL.md` |

Changes 2–9 arrived together as the security-hardening branch `claude/relaxed-ptolemy-hvkl0e` and
were merged in `dda445a`. Both that branch and change 1 add a check to `readiness.check_ready()`,
and the merge keeps both (`_check_buyer()` and `_check_operator_country()`).

### Where the fork's behaviour now differs from upstream's

- **Apollo addresses.** Upstream (`52f03b7`, not pulled) now gives Apollo-resolved addresses back to
  the hub with origin `apollo`. This fork keeps `apollo.CONTRIBUTES = False`, because Apollo's API
  terms forbid sharing its data.
- **The jurisdiction gate.** Upstream reads an unknown country as contributing. This fork reads it
  as `bad_config` (change 2).
- **Install.** Upstream ships on PyPI as `openoutfind`. This fork installs from git (*Open items*).

## Upstream commits not pulled

`git log main..upstream/main`, checked 2026-12-15:

| Upstream commit | What | Status |
|:--|:--|:--|
| `52f03b7` | An Apollo-resolved address is given back to the hub with origin `apollo`, and the legal notice and README say so | **Skipped.** It conflicts with the fork's Apollo stance (above). |
| `0da3a2d` | The belief that judge-or-search reads is kept until a page lands and saved in the store (`belief_store.py`); `openoutlearn` 1.0.1 scores and embeds in small batches | **Not yet reviewed.** It is a likely pull: a performance change with no conflict expected (it merges cleanly with `main`). |
| `a8ba128` | ARCHITECTURE lists `belief_store` | Pull together with `0da3a2d`. |

## Open items

1. **A PyPI name for the fork.** Until there is one, installs come from git
   (`uvx --from git+https://github.com/Tasima/OpenOutFind outfind …`). To turn publishing on:
   - rename `[project].name` in `pyproject.toml`;
   - register a PyPI trusted publisher for that name against `.github/workflows/deploy.yml` and
     environment `pypi`;
   - push the base tag `v<base>.0` to the fork;
   - set the repository variable `PYPI_DIST_NAME`.
2. **Pull `0da3a2d` + `a8ba128`?** See the table above.
3. **The contacts store.** The fork still reads from and contributes to upstream's hub at
   `hub.openoutreach.app` (`contacts.service.DEFAULT_HUB_URL`), operated by upstream's maintainer,
   unless `OPENOUTFIND_HUB_URL` names another (change 13) or is `off` (change 22). The default is a
   deliberate choice that stays open (rule 4).
4. **Affiliate links.** The BetterContact signup link (`?fpr=openoutreach`) and the funding section
   of the legal notice are upstream's, and they credit upstream. Whether to keep them is the fork
   maintainer's call.
5. **The plugin manifests** name "OpenOutFind (Tasima fork)" with no contact email. Add one if the
   fork wants plugin users to reach it.

## Rules for the fork

1. **Independent fork.** `main` is the fork's. Upstream is a source pulled from selectively, never
   a branch tracked automatically. No fork change has to be upstream-ready, though sending one back
   as a PR is welcome.
2. **Pulling from upstream** happens on a dedicated branch, `sync/upstream-<YYYY-MM-DD>`, by merge or
   cherry-pick. Every upstream commit since the last sync is logged in *Upstream commits not pulled*
   (or moved out of it) with a reason. The full suite passes before the branch merges to `main`.
   When both sides add a migration to one app, use `makemigrations --merge` and never renumber.
3. **Every fork change gets a row** in *Changes from upstream* (what, why, commits, files) in the
   same PR as the change. A change that makes the fork behave differently from upstream also gets a
   line under *Where the fork's behaviour now differs*.
4. **The publishing identity is the fork's.**
   - Never publish under upstream's names: PyPI `openoutfind`, `ghcr.io/eracle/…`, upstream's
     sponsorship.
   - Never trigger upstream's infrastructure, such as a `repository-dispatch` to upstream's hub
     repo.
   - Using upstream's *services* (the contacts store) is a deliberate, recorded decision (*Open
     items*), never a default nobody chose.
5. **Licence.** The fork stays Apache-2.0. Keep upstream's copyright and attribution, and keep
   [LICENCE.md](LICENCE.md) unchanged. This file is the fork's notice of modified files
   (Apache-2.0 §4(b)): a file named in *Changes from upstream* was modified by the fork.
6. **Security fixes come first.** They take priority over feature work and over pulling from
   upstream, and are recorded here like any other change. When one applies to upstream too, offer it
   upstream as well.
7. **Upstream's architecture still binds**, unless a row here records a deliberate departure:
   - no daemon, and a bounded `find`;
   - no sender, and no `openoutsend` import;
   - the environment as the only configuration;
   - stdout carries results only;
   - spending is opt-in;
   - the GP trains on the LLM's verdict alone.

   [CLAUDE.md](CLAUDE.md) and [ARCHITECTURE.md](ARCHITECTURE.md) state these, and they are
   maintained for the fork.
8. **The CLI contract has four readers**: the code, CLAUDE.md, ARCHITECTURE.md and
   `skills/find-leads/SKILL.md`. A change to a verb, flag, export column or `ErrorType` lands in
   all four in one PR.
