# Integration evaluation: OpenOutFind as a package, and its reach in Africa

Written 2026-12-18 against the fork at `8fb3223`. It answers three questions an integrating app asks:

1. Can this repo be installed as a library and return information?
2. Which African countries can BetterContact Lead Finder, the only discovery source, reach?
3. What would it take to pull discovery data from other sources (idea only, nothing built)?

It also checks the claims of the note *OpenOutFind integration option 2 (install as a package)*
(2026-12-18), which read upstream's README as of 2026-12-03.

Claim labels, as in that note: **verified** means checked against the code (cited as `path:line`),
a run, or a dated source. **Asserted** means reasoned but not checked. **Estimated** means a
prediction.

## Bottom line

- **Q1: yes.** The package has a Python API that returns data: `openoutfind.setup`, `exclude`, `find`
  and `leads` (`openoutfind/__init__.py:28-84`, from upstream `6d74395`, 2026-12-05). The note
  missed it because its README copy predates that commit (verified). For an app that is not
  OpenOutFind, the command door (`outfind find N --json` as a child process) is still the safer
  default, for different reasons than the note gives:
  - the four functions carry no stability promise (CLAUDE.md:15, "No API backward compat");
  - they need one Django store per process.

  The note's adapter sketch breaks on every run that stops short (see *Q1* below).
- **Q2: all 54 African countries are accepted, but people reached per country is unmeasured.**
  - BetterContact's taxonomy accepts every African country as a `lead_location` value, under exact,
    case-sensitive spellings (verified).
  - It publishes no coverage figures for Africa or any African country (verified).
  - The only ceiling available is LinkedIn membership: for example Zimbabwe 1.40M, Egypt 20.0M and
    South Africa 19.0M in late 2026.
  - The fork's own place casing broke two African countries: `Côte d'Ivoire` always, and
    `Guinea-Bissau` in later rounds (verified by running it). It broke four more outside Africa.
    **Fixed 2026-12-18**: the country is now checked against the list and sent as the list spells
    it (FORK.md change 21).
  - A count probe was not run: the account is free (50.0 credits, the signup gift) and its 10 free
    Lead Finder searches were used up on 2026-12-15.
- **Lead Finder is no longer free.** BetterContact's API docs charge **0.1 credit per lead
  returned**, each page billed on its own; a search that matches nothing is free (verified,
  2026-12-18). The repo said discovery was "billed nothing" until FORK.md change 23 (2026-12-19).
- **The hub receives more than the note says.** With a hub token, every discovery page goes to
  `hub.openoutreach.app`, with or without `--emails`: people's profile fields, embedding vectors and
  employer records (verified). A Zimbabwean campaign passes every gate.
- **Q3: there is no discovery seam.** About 20 places outside the client assume Lead Finder; about 8
  of those are search semantics the walk depends on. None of the sources checked plugs in as it is.
  The cheapest route to other data is feeding rows straight to the qualifier (Tier C below), not a
  new search source. **Since 2026-12-21 discovery's address and key are configurable** (FORK.md
  change 30), so a Tier A source behind a Lead-Finder-shaped adapter plugs in with no seam, and
  the hub is off while it is set (change 31). The operator chose `linkedin_scraper` as that source, run
  locally (*Q3* below).

## Q1. Installing it and getting data back

### Install

| | Command | Note |
|:--|:--|:--|
| The fork, pinned | `openoutfind @ git+https://github.com/Tasima/OpenOutFind@<commit>` | The fork is not on PyPI (FORK.md, *Open items* 1). The commit must be pushed first |
| The fork, editable | `pip install -e ../OpenOutFind` | State then lives **in the checkout** (`data/db.sqlite3`, `.cache/fastembed`), not `~/.openoutfind` (`defaults.py:25-32`) |
| PyPI | `pip install openoutfind` | Installs **upstream** (1.0.3, 2026-12-14), not this fork. The library API first ships in 1.0.1 |

- Python 3.12 or newer is required (`pyproject.toml:17`). The repo's own venv runs 3.14.6.
- The fork and upstream share the distribution name `openoutfind`, so one environment can hold only
  one of them. A bare `openoutfind` requirement elsewhere can replace the fork.

**Dependency pins a host inherits** (verified from `pyproject.toml` and the installed set):

- `Django>=5.2,<7`, `pandas<3`, `huggingface_hub<1`, `anthropic<3`, `pydantic-ai-slim<3`.
- numpy below 2.6: pymc needs pytensor <3.5, pytensor 3.4.1 needs numba <=0.68.1, and numba 0.68.1
  needs numpy <2.6.
- The ML stack: onnxruntime, numba/llvmlite and pyarrow.
- `griffe<2` is a stale pin. pydantic-ai-slim 2.81 needs griffelib >=2, and the two install the same
  top-level package.

**P0, a local install and import test** (Probes A and B of the note, run 2026-12-18): see *P0
result* at the end of this section.

### The Python door: `import openoutfind`

```python
import openoutfind

openoutfind.setup(db="/data/campaign-7/store.sqlite3")   # Django on this store, migrated
openoutfind.exclude(already_shown)                          # like --exclude
result = openoutfind.find(10, brief=None, should_stop=over_budget)
rows = openoutfind.leads()                                  # list[dict], the --json records
```

- **A bare `import openoutfind` has no side effects** (verified by running it). It loads only the
  standard library and not Django. Importing a model module without `setup()` raises
  `ImproperlyConfigured`, as the note predicted; that only shows `setup()` must come first.
- **`find()` returns a `JobResult`** (`core/job.py:56-79`) with these fields:
  - `goal`;
  - `produced_ids` (the Lead primary keys this run added);
  - `stopped_because` (`None` when the goal was met, otherwise an `ErrorType`);
  - `detail`, `payload` and `elapsed`;
  - the properties `produced` and `reached`.
- **`leads()` returns every accepted lead in the store** as the 16-key export record
  (`core/export.py`, `JSON_FIELDS`). To get only the leads `find()` just produced, filter on
  `produced_ids`.
- **What it costs.** `find()` runs `check_ready()` on every call, which:
  - checks the required variables;
  - pings the LLM;
  - writes the operator row;
  - registers with the hub if an operator email is set.

  It spends LLM tokens and Lead Finder credits, but buys no email addresses: the library has no way
  to ask for them.

**Limits, all verified:**

- **One store per process.** Django reads its settings once, and a second `setup(db=)` is ignored
  without an error.
- **A Django host** must adopt the apps instead, by splatting `defaults.APPS` and
  `defaults.app_settings()` into its own settings. The store then lives in the host's database, and
  `setup()`'s `migrate` runs the host's migrations too.
- **Process-wide side effects.** Importing the settings sets `DJANGO_ALLOW_ASYNC_UNSAFE=true` and
  creates the database's folder. `setup()` writes Django's migration messages to `sys.stderr`.
- **Errors.**
  - `unanchored` and `buyer_unclear` are raised mid-run rather than returned in the `JobResult`.
  - `KeyboardInterrupt` is caught inside the work loop and returned as `goal_unreached`, but not
    during `check_ready()`.
  - `find(brief="")` replaces the store's judging rules with empty ones, where the CLI refuses an
    empty brief.
- **`exclude()` lives in a `ContextVar`**, so a plain worker thread does not see the list.
- **What only the CLI can do:** buy addresses (`--emails`), `--agent-qualify`, `--labels`, stream rows
  as they land, and report `status` / `next_action`.

**Verdict.** Use the Python door in a dedicated worker process that owns one store. For a
monolith, the command door gives the same data with process isolation. Neither door is a
versioned contract. The CLI's output is the more stable of the two, because its record "only ever
adds" and has four readers kept in step (FORK.md rule 8), plus an example held to the code by a
test (`openoutfind/contract/find.json`, below).

### The command door: `outfind find N --json`

What actually comes out (verified, `core/management/commands/find.py:74-76, 236-253, 339-355`,
`core/management/base.py:43-67`):

- **stdout**: JSON Lines, one 16-key record per line, ASCII-only, flushed per record. The
  sixteenth, `company_linkedin_url` (FORK.md change 34), is the employer's LinkedIn page as the
  person's own row reported it: join a person to a company you already hold on it.
  - Without `--new`, it starts with **every lead already in the store**, then streams new ones.
  - With the `emails` unit, one `lead_id` can appear twice.
- **stderr**, with no `--debug` or `--log-level`:
  - **goal met, exit 0**: one line, the run object
    `{"goal", "produced", "reached", "stopped_because", "detail", "next_action", "rows"}`, plus
    `labels` with `--labels`;
  - **stopped short inside the job, exit 1**: the run object, **then** a second line
    `{"error": {"type", "message", …payload}}`. This covers `goal_unreached`, `*_pending`,
    `provider_*`, `llm_unavailable`, `bad_config` from the model and, since FORK.md change 24,
    `buyer_unclear` and `unanchored`;
  - **failed before the job, exit 1**: the error object only. This covers missing variables, the
    LLM ping and `--brief`/`--labels`;
  - **usage error**: argparse text, exit 2;
  - **a bug**: a traceback, exit 1.
- **Third-party noise** can still reach stderr under `--json` (asserted, not observed): Python
  warnings, and huggingface_hub progress bars on a cold model cache.
- **`lead_id` is the store's own row id** (`core/export.py:131`). It is stable within one store, and
  two `--db` stores reuse the same ids.

**Corrected rules for a subprocess client** (the note's `OpenOutFindClient`):

1. Run `<venv>\Scripts\outfind.exe` (Windows) or `<venv>/bin/outfind`, or `<venv python> -m openoutfind`,
   with `find N --json --new --db <one file per campaign>`.
2. Build the child's environment explicitly:
   - remove `DJANGO_SETTINGS_MODULE`, which `__main__.py:96` takes with `setdefault`, so a Django
     host's settings would leak in;
   - set `PYTHONUTF8=1`;
   - set the required variables: `OPENOUTFIND_PRODUCT_DOCS`, `OPENOUTFIND_CAMPAIGN_TARGET`,
     `OPENOUTFIND_BETTERCONTACT_API_KEY`, `OPENOUTFIND_AI_MODEL` and `OPENOUTFIND_LLM_API_KEY`
     (the last two not under `--agent-qualify`), plus `OPENOUTFIND_BUYER`;
   - leave `OPENOUTFIND_OPERATOR_EMAIL` and `OPENOUTFIND_CONTACTS_API_TOKEN` unset unless hub
     sharing is wanted (see *What leaves the machine*).
3. Read stdout line by line. Upsert last-wins on `(store, lead_id)`, or on the normalised
   `linkedin_url`, which works across stores. Ignore keys you do not know.
4. **Never `json.loads` all of stderr.** Split it into lines and parse those starting with `{`. The
   last object with `error` is the error; the last with `goal` and `reached` is the run.
5. Classify on `error.type`, not on the exit code:
   - exit 0 is complete;
   - `goal_unreached` is partial, and its rows are still on stdout;
   - `provider_unavailable`, `llm_unavailable` and `unanchored`: retry later;
   - `provider_rate_limited`: back off;
   - `provider_out_of_credits`: top up;
   - `provider_auth`, `onboarding_incomplete`, `bad_config` and `buyer_unclear`: configuration, so
     do not retry;
   - exit 1 with no error object is a crash.
6. Add your own timeout. `find` has none by design, and a market where every lead is rejected runs
   until the walk drains. On POSIX, end it with SIGINT so the rows found so far still come back.
7. Run at most one `find` per store at a time.

The note's contract-test idea holds. Its fixtures should include a two-object stderr and an
error-only stderr.

**The fork now ships those fixtures** (FORK.md change 35): `openoutfind/contract/find.json` holds
one record and the stderr lines of a met goal, a short run and a refused one, and
`tests/core/test_contract.py` holds it to the code. A client reads it from the installed package,
so the example always matches the commit it pins:

```python
from importlib import resources
import json

example = json.loads(
    resources.files("openoutfind").joinpath("contract", "find.json").read_text(encoding="utf-8"))
```

Run the client's own reader over `example["record"]` and each list under `example["stderr"]`. The
file promises keys and value kinds; the text of a `message` or a `detail` can change.

### P0 result

Run 2026-12-18 on Windows 11 with Python 3.14, in a fresh venv. It installed the fork from the
local checkout (a wheel build, not editable) and `linkedin_scraper` editable. All four checks pass
(verified):

- **The install**: about 17 minutes, almost all of it downloads; a first attempt died on a broken
  download. `pip check`: no broken requirements. It resolved Django 6.1.4, numpy 2.5.5 and pymc
  6.5.0, and installed `griffe` 1.15.0 beside `griffelib` 2.4.1, so the stale pin causes no conflict
  today. `buyer_templates/` ships in the wheel.
- **Both packages import together** under `python -I`. Django is not loaded by `import openoutfind`.
- **A model import without `setup()`** raises `ImproperlyConfigured`.
- **`setup(db=…)` then `leads()`**, with `DJANGO_SETTINGS_MODULE`, the operator email and the hub
  token unset: the migrations ran on the new file, and `leads()` returned `[]`. The run took about
  6 s and made no network call (asserted: nothing configured could make one).

Not tested: `find()`, which needs an LLM key and spends Lead Finder credits.

## Q2. Which African countries can BetterContact reach?

### What BetterContact says

- **The filter accepts all 54.** BetterContact's taxonomy lists 209 countries for `lead_location`
  when the value has no comma; 54 of them are African.
  - The lookup is **exact and case-sensitive**, and a value off the list "silently matches nothing"
    (doc.bettercontact.rocks/api-reference/taxonomies, read 2026-12-18).
  - A comma sends the value to an address parser instead (`"Harare, Zimbabwe"`).
- **These spellings count 0**: Ivory Coast, Cote d'Ivoire (no accent), Republic of the Congo,
  Congo (DRC), DR Congo, Swaziland, Cape Verde, The Gambia, São Tomé and Príncipe (accented) and
  United Republic of Tanzania. Réunion, Mayotte, Western Sahara and Somaliland are not on the list at
  all.
- **No coverage claim.** None of BetterContact's pages makes one: homepage, Lead Finder, pricing, the
  20 named providers (last updated 2026-09-20), services, compliance, or the knowledge base. Its
  services page gives regional find rates for US & CA, EMEA, LATAM and APAC, with Africa not shown
  separately. The only Africa remark found is a 2026-04-28 webinar recap: "coverage varies by region
  and industry".
- **Third-party reviews**, mostly from competitors, say coverage is strongest in the US, the UK and
  Western Europe. None measures Africa.

### What the fork sent, until 2026-12-18

**Fixed in FORK.md change 21.** `discovery.COUNTRIES` holds the list. `place_of` sends its spelling,
and the initial population refuses a country the list lacks, naming the closest listed ones. What
follows is what the fix replaced.

The market country is not an environment variable. The LLM writes it into the initial population
(or `--population` passes it), and `discovery.as_place` re-cases it before every search
(`discovery.py:230-242`). Composed rounds re-derive it from a lowercased copy
(`core/pipeline/terms.py:35`, `compose.py:70-72`). Run over all 209 names (verified, 2026-12-18):

| Country | Written searches send | Composed searches send |
|:--|:--|:--|
| Côte d'Ivoire | `Côte D'Ivoire` | `Côte D'ivoire` |
| Guinea-Bissau | `Guinea-Bissau` (correct) | `Guinea-bissau` |
| Timor-Leste, U.S. Outlying Islands, Cocos (Keeling) Islands, Heard and McDonald Islands | correct | `Timor-leste`, `U.s. Outlying Islands`, `Cocos (keeling) Islands`, `Heard and Mcdonald Islands` |
| The other 52 African and 149 other names | unchanged | unchanged |

- A wrong spelling counts 0. The walk marks the search dead, and with it every search holding the
  same terms (`docs/data-sources.md`, *What an answer means*).
- A Côte d'Ivoire campaign is therefore expected to find nobody (estimated, unprobed).
- The INFO log shows each search's filters and its 0 leads, but the line saying the search is dead
  is DEBUG only (`core/pipeline/walk.py:149-167`), and nothing names the misspelling. The run ends
  `goal_unreached`.
- The same happened when the LLM wrote a variant above, such as `Ivory Coast` or `DR Congo`: only
  the country *code* was validated. Now the name is refused too, and the model is asked again
  (`--population` is `bad_config`).

Two more things hold for every African market (verified from code, untested on African rows):

- **Leave the state empty.** Outside the US, Lead Finder returns no state on a row
  (`core/pipeline/terms.py:127-129`), so the store never learns provinces. If every written search
  names a province, no whole-country search is allowed (`core/pipeline/search_arms.py:128-129,
  262-266`), and one misspelt province leaves the campaign with nothing alive.
- **Composed searches need a company tag** (`core/pipeline/compose.py:157-158`). If African company
  pages carry few LinkedIn tags, composed searches are thin and the walk drains early (estimated).

### The ceiling: LinkedIn membership

Lead Finder "combines multiple B2B databases with AI-powered web crawling to extract data from
LinkedIn profiles" (bettercontact.rocks/blog/linkedin-data-scraping, 2026-11-29). The fork also
drops any row without a LinkedIn URL. So LinkedIn membership is an upper bound on whom a campaign
can reach. It is **not** a count of Lead Finder's records.

These are registered members aged 18 and over, not active users. The figures mix three dated
sources:

- **D27**: DataReportal Digital 2027, data October 2026;
- **D26**: DataReportal Digital 2026, data late 2025;
- **WPR**: World Population Review 2025, citing NapoleonCat.

| Lead Finder value | LinkedIn members | Source | | Lead Finder value | LinkedIn members | Source |
|:--|--:|:--|:-:|:--|--:|:--|
| Egypt | 20.0M | D27 | | Burkina Faso | 463K | WPR |
| South Africa | 19.0M | D27 | | Mali | 439K | WPR |
| Nigeria | 14.0M | D27 | | Malawi | 420K | D26 |
| Morocco | 8.4M | D27 | | Togo | 404K | WPR |
| Kenya | 7.9M | D27 | | Somalia | 394K | WPR |
| Algeria | 6.9M | D27 | | Guinea | 312K | WPR |
| Ghana | 4.0M | D27 | | Gabon | 281K | WPR |
| Tunisia | 2.7M | D26 | | Congo | 225K | WPR |
| Côte d'Ivoire ⚠ | 2.2M | D27 | | Liberia | 203K | WPR |
| Ethiopia | 1.8M | D26 | | Sierra Leone | 193K | WPR |
| Uganda | 1.8M | D26 | | Mauritania | 175K | WPR |
| Tanzania | 1.7M | D26 | | Niger | 174K | WPR |
| Cameroon | 1.6M | D26 | | Gambia | 167K | WPR |
| Senegal | 1.5M | D26 | | Eswatini | 150K | D26 |
| **Zimbabwe** | **1.40M** | D27 | | Lesotho | 150K | D26 |
| Angola | 1.4M | D26 | | Chad | 134K | WPR |
| Zambia | 1.1M | D26 | | South Sudan | 117K | WPR |
| Democratic Republic of the Congo | 980K | D26 | | Burundi | 109K | WPR |
| Mozambique | 880K | D26 | | Cabo Verde | 92K | WPR |
| Sudan | 710K | D26 | | Djibouti | 91K | WPR |
| Libya | 700K | D26 | | Seychelles | 57K | WPR |
| Mauritius | 630K | D26 | | Comoros | 46K | WPR |
| Benin | 615K | WPR | | Equatorial Guinea | 46K | WPR |
| Madagascar | 573K | WPR | | Central African Republic | 45K | WPR |
| Rwanda | 570K | D26 | | Guinea-Bissau ⚠ | 34K | D26 |
| Botswana | 510K | D26 | | Sao Tome and Principe | 15K | WPR |
| Namibia | 500K | D26 | | Eritrea | 12K | WPR |

⚠ marks the two countries the fork misspelt until 2026-12-18 (see above).

Three things push the reachable number below these figures:

1. **LinkedIn-derived datasets hold fewer people than LinkedIn has.** People Data Labs' resume
   dataset (v36.2) holds 44–64% of the DataReportal figure where both exist, for example South
   Africa 10.8M and Kenya 3.47M. It has no Zimbabwe, Ethiopia or DR Congo row (verified).
2. **The fork drops rows without a headline.** That was about 40% of rows when measured, on
   non-African data (`discovery.py:187-202`).
3. **The informal sector is out of reach.** It is 58.5% of Zimbabwe's employed (ZimStat QLFS, Q2
   2025), and about 86% Africa-wide (ILO 2018).

So a realistic Zimbabwe ICP slice is thousands to low tens of thousands of people (estimated, a
chain of borrowed ratios). Only a count probe replaces that guess.

The other meaning of "reach", the email finder's hit rate on African leads, is not published by
BetterContact for Africa and was not measured.

### The count probe that was not run

A Lead Finder search with `limit=1` returns the whole query's count in `summary.leads_found`, and
the result carries `credits_consumed` and `credits_left`. One search per country costs at most 0.1
credit, so at most 5.4 credits for all 54, and about 160 requests (11 minutes) inside the fork's
15-per-minute budget.

```json
POST https://app.bettercontact.rocks/api/v2/lead_finder/async
{"filters": {"lead_location": {"include": ["Zimbabwe"]}}, "limit": 1, "offset": 0}
```

Then poll `GET …/lead_finder/async/{request_id}` until `status` is `terminated`.

On 2026-12-18 the account check (`GET /account`, free) read `credits_left: "50.0"`. That is the
signup allowance of an account with no active plan. Such accounts get **10 Lead Finder searches in
total, of at most 25 leads, counted on every call**, and the fork's 2026-12-15 live run used them
up (`docs/testing.md`, FORK.md change 14). So no search was sent. A paid plan lifts the cap
(Starter is $15 a month for 200 credits). The same probe would then also settle:

- whether `Côte D'Ivoire` really counts 0;
- how the address path treats `Harare, Zimbabwe` against `Harare Province, Zimbabwe`;
- whether African rows carry a headline, company tags, a size band and a state.

`credit_balance()` floored the balance to a whole number until FORK.md change 23 (2026-12-19), so a
0.1-credit charge never showed in `status`; it is a float now.

## What leaves the machine

| Recipient | What | When |
|:--|:--|:--|
| The hub (`hub.openoutreach.app`, or `OPENOUTFIND_HUB_URL`) | **Every Lead Finder page**, rows dropped for no headline included: LinkedIn URL, searched country, name, headline, title, seniority, industry, location, employer name, domain and industry, and a 384-number vector of the profile. Also one record per employer: description, tags, size band, headquarters and a vector. **Nothing at all while a custom source is set** (`OPENOUTFIND_LEAD_FINDER_URL`: no page, lookup, give-back or registration, FORK.md changes 30 and 31) | On every harvest of a Lead Finder page, **with or without `--emails`**, whenever a hub token is in hand and the searched country and the operator's country are outside the EEA/UK/CH (`core/pipeline/discover.py:harvest`, `contacts/service.py:169-223`) |
| The hub | A lead's LinkedIn URL (`resolve`) | Only with `--emails`, and with no jurisdiction gate (`contacts/service.py:81-97`) |
| The hub | URL, country and found email (`contribute`) | After a BetterContact hit, never after an Apollo one. This can happen in a later run without `--emails`, when an earlier run's lookup finishes |
| The hub | The operator email and build sha (`register`) | When the email first lands on the store, and at the end of every CLI `find` |
| The LLM provider, and every fallback | Title, company, size, location, tags and `profile_text`, but no name or URL | Every verdict (`core/pipeline/qualify.py:240-262`) |
| BetterContact or Apollo | Search filters (discovery); the LinkedIn URL only (enrichment) | |
| HuggingFace | Nothing about leads; it serves the embedding model download | First run |

**A hub token** comes from `OPENOUTFIND_CONTACTS_API_TOKEN`, or is minted from the operator email.
The email is written once to the store's operator row and kept after the variable is unset
(`core/readiness.py:204-222`).

**For zero hub traffic, use a store that never saw an operator email, and set no token.** As a
backstop, `OPENOUTFIND_HUB_URL=http://127.0.0.1:9` keeps any attempt on the machine. Setting
`OPENOUTFIND_OPERATOR_COUNTRY=zw` changes nothing, since Zimbabwe is not in the EEA/UK/CH gate.

**Law (asserted, not legal advice):**

- Zimbabwe's Cyber and Data Protection Act [Chapter 12:07], s28, allows a transfer abroad only with
  adequate protection, and "solely" for tasks within the controller's competence. Pooling profiles
  in a third party's shared store is hard to fit there.
- Nigeria's NDPA s41-43 and South Africa's POPIA s72 have no legitimate-interest ground for
  transfers either.
- Sending profiles to a foreign LLM API is also a cross-border disclosure.
- Where the hub is hosted is not stated in the repo.

## Q3. A discovery adapter for other sources (idea only)

### Where Lead Finder is assumed today

The email finder already has a seam: `enrichment/provider.py` with its seven names
(`docs/data-sources.md`, section 1). Discovery has none. Lead Finder specifics show up in about 20
places outside the client.

**An adapter could translate these** (names and transport):

- field names;
- the casing of places;
- the async submit-and-poll;
- the request budget, the 429 backoff and the quota error;
- the hub's shared field names and the `Lead.source_fields` keys.

**The walk depends on these** (semantics):

- **Text matching.** The analyzers copy Lead Finder's: no stemming, phrase tags, no AND of two tags
  (`core/pipeline/analyzers.py`, `terms.py:124-147`).
- **The 12 seniorities.**
- **Paging.** 200 rows a page and a reach of 50 pages (`core/models.py`).
- **The count.** A total count at offset 0, which the belief model and the drained test read.
- **Dead, transport and bottom.** An empty page with a count of 0 means dead, one with a positive
  count means a transport glitch, and an empty page means the bottom.
- **Search is free.** The cost model prices a page at time alone (`core/ml/calibration.py:221-227`),
  which is already wrong for Lead Finder.
- **The population.** "Everyone on LinkedIn in the country" behind the keyword prior
  (`keyword_guess.COUNTS_MEAN`).
- **LinkedIn URL is identity.**

`docs/data-sources.md` section 3 has the detail, and
[discovery-data-shape.md](discovery-data-shape.md) the full contract a Tier A source must meet,
prompt templates included.

### A seam, sketched

A module mirroring `enrichment/provider.py`, chosen by `OPENOUTFIND_DISCOVERY_SOURCE` (default
`leadfinder`). A misspelt name is `bad_config` at `check_ready`. Each source module carries:

| Name | What it is |
|:--|:--|
| `NAME`, `SIGNUP_URL`, `is_configured()` | As for a finder |
| `SHARES_PAGES` | Whether its pages may go to the hub: discovery's twin of `CONTRIBUTES`. Today it is all or nothing by address: `harvest` shares Lead Finder's pages and never a custom source's (`discovery.is_custom_source`, FORK.md change 30). With several sources it would become per source, off by default |
| `CHARGES_PER_ROW` | Searching spends. CLAUDE.md's rule that spending is opt-in then needs a flag for discovery too |
| `CAPS` | page size, last page, offset or cursor paging, whether it returns a count, whether an empty page means zero, tag phrases, the seniority list, the place form, and the analyzer module |
| `POPULATION` | The wording that replaces `COUNTS_MEAN` and the market default |
| `search(terms, shape, page)` | Returns canonical rows (Lead Finder field names stay the internal vocabulary), the count and the ready time. It raises `ProviderUnavailable` with an `ErrorType` |

Lead Finder becomes the first module: `discovery.search`, `Terms.to_filters` and `as_place` move
into it. Code that would change:

- `walk._fire_all` and `_take_in`, which catch `BetterContactUnavailable` by name today;
- `discover.discover` and `harvest`;
- `models.PAGE_SIZE`/`LAST_PAGE`;
- the seniorities in `search_arms` and `icp.WrittenSearch`;
- `keyword_guess`;
- readiness's `bettercontact` group;
- a migration adding `Search.source` and `Page.cursor`.

### Tiers, with the candidates checked

| Tier | What fits | What it takes | Effort (estimated) |
|:--|:--|:--|:--|
| A: Lead-Finder-shaped | The four filters with the same matching, a count at offset 0, offset paging, rows keyed on LinkedIn URLs | The adapter translates and the walk is unchanged. Each source needs its own analyzer, measured against live counts as `discovery.py:37-136` did for Lead Finder | Seam 3–5 days, then 1–2 weeks per source |
| B: different shape | No count, other filters, cursor paging, paid per row | Per-source fields in `belief`, `terms`, `compose`; a cursor column; a spend opt-in; count-less handling (today a `None` count on an empty page reads as dead); new prompts | 3–6 weeks |
| C: rows, no search | A CSV, a registry or directory dump | Feed `store_rows` and the qualifier directly with no walk: a `none` source, so readiness stops requiring the BetterContact key; an identity for rows with no LinkedIn URL; hub sharing off. The pieces exist inside the code; nothing exposes them | 4–8 days |

None of the people-search APIs checked fits Tier A as it is (verified from their docs, 2026-12-18):

- **Apollo People API Search**: free, gives `total_entries`, pages to 50,000. But it returns no
  LinkedIn URL, obfuscates last names, uses 11 seniorities and matches similar titles. A LinkedIn URL
  costs a paid enrichment per person, and its terms forbid giving data back (`CONTRIBUTES = False`).
- **People Data Labs**: a total, scroll paging, billed per record. Only 31.5% of records carry a
  LinkedIn URL, and its country table has no Zimbabwe row.
- **Coresignal**: Elasticsearch DSL, but returns IDs, with the count in headers. Full records cost a
  second call each.
- **Lusha v3**: a total and an ISO country filter, billed per result.
- **RocketReach**: no total count, so the walk cannot run on it unchanged.
- **Company-level only, no people**: Crunchbase, D&B Direct+, Google Places (20 a page, no count),
  Zimbabwe's company registry (no public API found), and Zimbabwe business directories (about
  1,000–14,000 firms).

**A hybrid worth one probe (unprobed):** a directory or registry supplies the companies, and Lead
Finder pages each company's staff. `discovery.py:295-301` suggests a `company_linkedin_url` filter
exists. If it does, African SMEs listed locally but thin on LinkedIn tags become reachable through
their employees' profiles. This is Tier C feeding Tier A.

**`linkedin_scraper`: ruled out here on 2026-12-18, then chosen by the operator on 2026-12-21, for
local use only.** The case against stands: scraping LinkedIn brings back the platform-ToS exposure
this tool exists to avoid, and Proxycurl was sued by LinkedIn in January 2025 and shut down in July.
What changed is Lead Finder: it now needs a paid plan (credits alone do not open it,
[discovery-data-shape.md](discovery-data-shape.md) §11). The operator decided to accept that
exposure for local use, on one condition: **no row from it may reach the hub.**

How the fork meets that condition (FORK.md change 30):

- `linkedin_scraper` runs a local adapter that speaks Lead Finder's submit/poll API at
  `http://127.0.0.1:8765/api/v2/lead_finder/async`, checks `X-API-Key` against its own token and
  answers from a local index of scraped LinkedIn data, in the shape
  [discovery-data-shape.md](discovery-data-shape.md) sets out. It is Tier A with no seam.
- `OPENOUTFIND_LEAD_FINDER_URL` points discovery at it, and `OPENOUTFIND_LEAD_FINDER_KEY` carries
  its token. The URL must be https or loopback http. The pair stands in for the BetterContact key
  at readiness. The token goes only to that URL, and the BetterContact key never does.
- With the URL set, `harvest` never calls `share_profiles` or `share_companies`, whatever
  `OPENOUTFIND_HUB_URL` says, so no page or employer from it is shared.
- A poll 404 from the adapter is an outage, and BetterContact's balance is not read for it.
- With the URL set the hub is off for the whole run (FORK.md change 31), as under
  `OPENOUTFIND_HUB_URL=off`: `resolve` never asks it for an address by a lead's LinkedIn URL,
  `contribute` gives nothing back and no operator email is registered. The operator chose this
  over leaving the lookup to `OPENOUTFIND_HUB_URL=off`, so the condition needs nothing more from
  them.

**Whichever tier, these change in the same PR:** a FORK.md row, CLAUDE.md, ARCHITECTURE.md,
`docs/data-sources.md`, `skills/find-leads/SKILL.md`, and a source-`INTERFACE` test mirroring
`tests/enrichment/test_provider.py`.

## The note's claims, checked

| # | The note said | Verdict | What is true |
|:-:|:--|:--|:--|
| 1 | No public Python API; the README documents only the CLI | **Outdated** | `setup`/`exclude`/`find`/`leads` since `6d74395` (2026-12-05). Documented in ARCHITECTURE.md *The library*; the README names it only in its file tree |
| 2 | Django wants to own the whole process; one settings module per process | Partly | One settings module and one store per process holds. A non-Django host can call `setup()`; a Django host adopts the apps instead |
| 3 | `pip install openoutfind` gives the `outfind` command | Partly | The console script mapping is right, but that installs upstream. The fork installs from git |
| 4 | Editable or pinned-commit install | Correct, with caveats | An editable install keeps state in the checkout. The fork and upstream cannot share an environment |
| 5 | Python 3.12 or newer | Correct | `pyproject.toml:17`. 3.14 works |
| 6 | Import side effects unknown; a model import without setup fails | Correct prediction | A bare import has none. A model import raises `ImproperlyConfigured`. That shows `setup()` comes first, not that the Python door is unusable |
| 7 | PyPI's newest is 0.1.44 | **Outdated** | 1.0.3 (2026-12-14), and it is upstream's |
| 8 | Django, with Lead, Company and Deal | Correct | Plus `Search`, `Page`, `PageLead`, `Brief`, `MarketGuess`, `KeywordGuess` and others |
| 9 | State at `~/.openoutfind/data/db.sqlite3` | Partly | Only for a non-editable install. Pass `--db` always |
| 10 | Config from `OPENOUTFIND_*` on every run; never prompts | Partly | Yes for configuration. The brief, walk, keyword guesses and operator email live in the store |
| 11 | JSON Lines on stdout, metadata on stderr; stderr might carry log lines | Partly | Log lines are suppressed. The real gap: a short run writes **two** objects |
| 12 | Records keyed on `lead_id` for idempotent ingest | Partly | `lead_id` is per store. Key on `(store, lead_id)` or the LinkedIn URL, and upsert |
| 13 | Exit 0 only when the count was met | Partly | Right, but exit 1 is shared by partial runs, configuration errors and crashes. Branch on `error.type` |
| 14 | Lead Finder is a paid licensed provider; search is free | **Wrong on cost** | 0.1 credit per lead returned (BetterContact docs, 2026-12-18); free accounts get 10 searches. The LLM is also used for the brief, the population, keyword guesses and a ping on every run |
| 15 | Emails go to the hub, only with `--emails` | **Wrong** | Every discovery page goes to the hub with any hub token, without `--emails` |
| 16 | Licence: Apache 2.0, a fork says GPLv3 | Correct | This fork is Apache-2.0 (`LICENCE.md`, `pyproject.toml:18`, FORK.md rule 5) |
| 17 | Which countries BetterContact covers: unknown | Partly answered | All 54 African countries are accepted; two were misspelt by the fork (fixed in change 21); people per country is unmeasured |
| 18 | `outfind check` spends nothing | Partly | No credits or searches, but one LLM ping (retried up to 3 times), a migrated DB, the operator row, and hub registration if an email is set |
| 19 | `find 3 --json` without `--emails` buys no addresses | Partly | True, but it spends credits and LLM tokens, may share pages with the hub, and prints the whole store without `--new` |
| 20 | Option 3 is a second venv, called by full path | Correct, with caveats | Use `<venv>\Scripts\outfind.exe` on Windows, strip `DJANGO_SETTINGS_MODULE`, and pass `--db` |
| 21 | The `OpenOutFindClient` sketch | **Breaks** | `json.loads(stderr)` fails on every short run. `rows` is the whole store. Use the corrected rules above |

Two more:

- The "no privileged in-memory hand-off" quote is about export consumers: ARCHITECTURE.md's "our own
  sender gets no privileged path". OpenOutreach itself installs these apps in its own registry.
- Against upstream, the fork adds `provider_rejected`, `buyer_unclear` and `llm_unavailable` to
  `ErrorType`, and the variables `OPENOUTFIND_BUYER`, `OPENOUTFIND_AI_MODEL_n` and
  `OPENOUTFIND_HUB_URL`. The JSON record is unchanged.

## Follow-ups (not done here)

1. ~~**Validate the country against BetterContact's taxonomy**~~ Done 2026-12-18 (FORK.md
   change 21).
2. **Lead Finder billing.** ~~The docs say discovery is free~~ and ~~nothing reads what a search
   is charged~~: done 2026-12-19 (FORK.md change 23). Every claim now says 0.1 credit per lead
   returned, per BetterContact's docs, not measured here, and each search's `credits_consumed` is
   metered (`meter.SEARCH_CREDITS`, `SEARCH_CREDITS_PER_LEAD`). **Still open:** the cost model prices
   a search at time alone (`calibration.search_cost`), and whether discovery spend becomes opt-in,
   like `--emails`, is a design decision. It needs the paid-plan probe above to confirm the charge.
3. ~~**`credit_balance()` floors** the balance, hiding 0.1-credit charges~~ Done 2026-12-19 (FORK.md
   change 23): it is a float, and `add_credits` fires below one lookup's price.
4. ~~**A 404 on a Lead Finder poll** is read as `provider_rejected` and kills the search~~ Done
   2026-12-19 (FORK.md change 23): a poll 404 reads the balance, and is `provider_out_of_credits`
   below 0.1 credit, otherwise `provider_unavailable`, which leaves no trace.
5. **The library**:
   - ~~return `unanchored` and `buyer_unclear` in the `JobResult`~~;
   - ~~refuse `brief=""`~~;
   - ~~make `exclude()` process-wide~~ — these three done 2026-12-19 (FORK.md change 24);
   - **still open:** decide whether `find()` should expose `buy_addresses`.
6. ~~**A hub switch** (`OPENOUTFIND_HUB=off`), rather than relying on "no email and no token" or a
   localhost sink.~~ Done 2026-12-18 (FORK.md change 22, `d9fe0ec`): `OPENOUTFIND_HUB_URL=off`.
7. ~~**Drop the stale `griffe<2` pin.**~~ Done 2026-12-19 (FORK.md change 26): `import pydantic_ai`
   works in a clean install that resolves griffe 2.
8. ~~**Upstream `0da3a2d`** (the belief kept between runs), relevant to a long-lived host process.~~
   Pulled 2026-12-19 with `a8ba128` on `sync/upstream-2026-12-18` (FORK.md change 28).
9. ~~**A custom source and the address lookup.**~~ Done 2026-12-21 (FORK.md change 31): a
   custom source switches the whole hub off, `resolve` and `contribute` included.
10. ~~**A custom source and the request budget.**~~ Done 2026-12-21 (FORK.md change 32): only
    requests to BetterContact's domain take a place in `bettercontact._BUDGET`.

## Sources

Read 2026-12-18 unless dated otherwise.

- BetterContact API docs: doc.bettercontact.rocks/api-reference/taxonomies, `credits`,
  `endpoint/lead_finder_post`, `endpoint/lead_finder_get`, `api_rate_limits` (all undated pages).
- BetterContact site: bettercontact.rocks (`/waterfall-lead-finder/`, `/pricing/`,
  `/trusted-data-providers/` updated 2026-09-20, `/services/`); blog *linkedin-data-scraping*
  (2026-11-29); kb.bettercontact.rocks article 13153270 (2025-12-14).
- PhantomBuster community webinar recap (2026-04-28).
- SyncGTM blog posts on BetterContact and on African B2B data. These are a competitor's, updated
  2026-12-15.
- DataReportal *Digital 2027* country reports (2026-11-05) and *Digital 2026* (2025-11);
  NapoleonCat; World Population Review, *LinkedIn users by country* (2025).
- People Data Labs docs: `/docs/countries` and `/docs/stats` (v36.2).
- Apollo `people-api-search`, RocketReach `people-search-api`, Coresignal pagination, Lusha
  prospecting, Google Places `searchText` references.
- ZimStat QLFS Q3 2024 and Q2 2025.
- Zimbabwe Cyber and Data Protection Act [Chapter 12:07] (No. 5 of 2021); Nigeria Data Protection
  Act 2023; POPIA s72 (popia.co.za reproduction).
- PyPI JSON for `openoutfind`.
