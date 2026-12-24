# Configuration

**Configuration is the environment.** Every value a person answers is read from `OPENOUTFIND_*` on
every run (`core/config.py`) and nothing is written down — there is no config row, no wizard and no
Admin page for it. An install runs exactly one ICP, so there is nothing to name and nothing to
select between. There are no social-network credentials either; OpenOutFind is browserless and uses
no such account.

The reason is what this program is: a library, a pipe stage and a scripted command, none of which
can answer a prompt, and an agent supplies its environment on every invocation and has nothing to
remember. An operator who wants to be *asked* runs the wizard in
[OpenOutreach](https://github.com/eracle/OpenOutreach), which owns the human half and exports these
names.

## The variables

Set these and run `outfind check` — or go straight to `outfind find 10`, which checks the same
things before it starts working.

| Variable | Group | Notes |
|:---------|:------|:------|
| `OPENOUTFIND_PRODUCT_DOCS` | campaign | what it does, who it's for, the problem it solves |
| `OPENOUTFIND_CAMPAIGN_TARGET` | campaign | who you're going after and the outcome you want |
| `OPENOUTFIND_MAX_PER_COMPANY` | campaign | optional. The most qualified leads one company may supply, e.g. `2`. Once a company has that many, discovery stops taking its rows and its stored leads are never put up for a verdict. Unset, no cap; anything but a whole number ≥ 1 stops the run |
| `OPENOUTFIND_BUYER` | campaign | optional. `company` (a person inside a company that buys: which companies, which role families in them), `person` (someone running their own practice, where person and business are one), `channel` (a partner firm — agency, consultancy, integrator, reseller — that resells or recommends the product to its own clients; the one shape that takes agencies and consultants as buyers) or `public` (a role in a public institution that buys through procurement: institutions by kind and LinkedIn industry label). The brief is written from `templates/<shape>/brief.j2`. Blank, the shape is inferred from the two texts by `templates/infer.j2`, and texts that do not say stop the run as `buyer_unclear` before any search. A misspelt value stops the run as `bad_config`. The fill-in customer description for each shape is `templates/<shape>/description.txt` |
| `OPENOUTFIND_AI_MODEL` | llm | `provider:model`, e.g. `anthropic:claude-sonnet-4-5-20250929`; bare `gpt-*`/`claude-*`/`gemini-*` are auto-prefixed. Providers: openai/anthropic/google/groq/mistral/cohere/openai_compatible |
| `OPENOUTFIND_LLM_API_KEY` | llm | **verified by one live ping before every run** — a key rotated out from under a timer fails before a lead is chosen, not mid-pass |
| `OPENOUTFIND_LLM_API_BASE` | llm | required for `openai_compatible:*`, ignored otherwise |
| `OPENOUTFIND_AI_MODEL_2`, `OPENOUTFIND_LLM_API_KEY_2`, `OPENOUTFIND_LLM_API_BASE_2` (then `_3`…) | llm | optional. A fallback model, the same triple as the primary, read in order until the first unset `AI_MODEL_n`; an `AI_MODEL_n` without its `LLM_API_KEY_n` is a missing variable. When a model is rate-limited past its retries, out of quota, overloaded or unreachable, the call moves to the next. A quota or rate-limit failure benches that model for the rest of the run (the next run tries it again); a rejected key, a bad request or an unknown model still stops the run. With every model at capacity the run stops as `llm_unavailable`. The startup ping goes through the chain too. Meant for free-tier keys while developing: a fallback's verdicts train the GP like the primary's, and only the log says which model gave each |
| `OPENOUTFIND_BETTERCONTACT_API_KEY` | bettercontact | [free account, 50 credits, no card](https://bettercontact.rocks?fpr=openoutreach) (affiliate link, no markup to you). Powers **both** Lead Finder discovery (billed 0.1 credit per lead returned, per BetterContact's docs; not measured here) **and** work-email enrichment (one credit per verified address, only with `--emails`). Not required for discovery when a custom source is set (below) |
| `OPENOUTFIND_LEAD_FINDER_URL` | bettercontact | optional. **A custom discovery source**: the submit URL of a service that speaks Lead Finder's async API ([discovery-data-shape.md](discovery-data-shape.md)), e.g. `http://127.0.0.1:8765/api/v2/lead_finder/async`; the polls go to `<url>/<request_id>`. Blank is BetterContact's Lead Finder. A set value must be an `https://` URL, or `http://` to `localhost` / `127.0.0.1` / `[::1]`, with no query or fragment, since its key rides every call; anything else stops the run as `bad_config`. **While it is set the hub is off**, whatever `OPENOUTFIND_HUB_URL` says: no page, address lookup, give-back or registration reaches one, as under `OPENOUTFIND_HUB_URL=off`. A poll that answers 404 is read as an outage, and BetterContact's balance is not read for it. `outfind check` logs `discovery: custom source <host>` |
| `OPENOUTFIND_LEAD_FINDER_KEY` | bettercontact | required with `OPENOUTFIND_LEAD_FINDER_URL`, and only with it: the key the custom source checks in `X-API-Key`. Sent to that URL alone. Either one without the other is a missing variable. Together they stand in for `OPENOUTFIND_BETTERCONTACT_API_KEY` for discovery, which is then never sent to the custom source; the paid email lookup still needs its finder's key |
| `OPENOUTFIND_EMAIL_FINDER` | finder | optional. `bettercontact` (the default when blank) or `apollo`: the one finder that buys addresses in this run. There is no fallback between them. A misspelt name stops the run as `bad_config` |
| `OPENOUTFIND_APOLLO_API_KEY` | finder | required when the finder is `apollo`. Apollo's `people/match` by LinkedIn URL, one credit per person matched. In this fork an address Apollo resolved is **never** given back to the contacts store (`CONTRIBUTES = False`, since Apollo's API terms forbid sharing its data). Upstream reversed this in `52f03b7`, see [FORK.md](../FORK.md) |
| `OPENOUTFIND_OPERATOR_EMAIL` | account | optional. Your own inbox — the contacts-store key. Unset, the operator row is named `operator` and the install never talks to the hub (no free cached addresses, no give-back). Fills a blank row once; never replaces an email already there |
| `OPENOUTFIND_OPERATOR_COUNTRY` | account | optional. ISO 3166 alpha-2, e.g. `US` (`UK` is read as `GB`) — **your jurisdiction**, not your target market. Unset, the install contributes to the contacts store; a value that is not a code (`Germany`, `DEU`) stops the run as `bad_config` |
| `OPENOUTFIND_CONTACTS_API_TOKEN` | hub | optional. Without a token a run registers for one and keeps it for the length of the process; `register` is idempotent, so nothing is lost by not storing it |
| `OPENOUTFIND_HUB_URL` | hub | optional. The contacts store's address. Blank is upstream's hub, `https://hub.openoutreach.app`. A set value must be an `https://` URL (a path prefix is kept), or `http://` to `localhost` / `127.0.0.1` / `[::1]`, since the token and your email ride every call; anything else stops the run as `bad_config`. **`off` sends nothing to any hub**: no shared pages or employers, no address lookups or give-backs, no registration, whatever `OPERATOR_EMAIL` or `CONTACTS_API_TOKEN` is set. A set `OPENOUTFIND_LEAD_FINDER_URL` switches the hub off the same way. `outfind status` shows which hub is in use, or `off` |

A missing value is never a prompt: the run stops with **one** error naming every variable that would
have satisfied it. `OPENOUTFIND_DB` (or `--db PATH`) points any command at a different SQLite file.

Two variables only matter to the Django Admin (`make admin`): `OPENOUTFIND_SECRET_KEY` pins the key
its login cookies are signed with (unset, each process mints its own, so a restart signs you out),
and `OPENOUTFIND_DEBUG=1` turns Django's debug pages on — leave it off anywhere but your own machine.

## What the database holds instead

Only what the pipeline produced or measured, which is the line: *who made this value*.

| Where | What |
|:------|:-----|
| `Search` / `Page` / `PageLead` | the walk — every search written or fired, each page it fired in which round and who was on it, and the size band and market every search rides (written by `icp.write_initial_population`, copied by every search fired after) |
| `Brief` | the judging rules the prompts read and the buyer shape they were written for (`core/pipeline/brief.py`) |
| `MarketGuess` / `KeywordGuess` | the LLM's counts for the market and each keyword, the walk's prior (`core/pipeline/keyword_guess.py`) |
| `CalibrationBar` / `CalibrationDraw` | the measured spend bar and the verdicts drawn to measure it (`core/ml/calibration.py`) |
| `RunningMean` | the measured times the steering prices moves with (`core/meter.py`) |
| `Lead` with `synthetic=True` | the anchors — invented ideal leads the LLM wrote from the ICP, with the same `profile_text`, `source_fields` and embedding a real lead carries. Permanent once written, never contacted, never exported |
| `Lead` / `Company` / `Deal` | the leads themselves and the LLM's verdict on each |
| Django `User` | the operator — identity, written once, because a renamed variable must not rename the person a campaign belongs to |

The fitted GP is **not** in there. It is refit from the label rows whenever the evidence changes and
held in memory for the life of the process (`ml/qualifier.qualifier_for`), so a stored copy was a
cache of a value already derived.

## Sending mailboxes — there are none

The `Mailbox` model, the SMTP/IMAP credentials, the per-box signature, the measured daily cap and the
send-spacing clock all moved to [OpenOutSend](https://github.com/eracle/OpenOutSend) with
the sending leg. **Nothing here needs a mailbox**, and nothing asks for one.

## Your jurisdiction

Your `operator_country_code` is your own jurisdiction and nothing else — it decides whether this install
contributes to the contacts store (`geo.is_eea_located`): an EEA/UK/CH country turns the give-back
off, any other country or none leaves it on. The country a *lead* is tagged with comes
from the search that found them, and lives on the `Search` (and on `Lead.country_code`).

## Hardcoded Defaults (`core/conf.py`)

Not user-configurable; edit the source to change.

| Key | Value | Description |
|:----|:------|:------------|
| `COLLECT_BACKOFF_BASE_S` / `COLLECT_BACKOFF_MAX_S` | `5` / `30d` | The lookup poll doubles its delay on every still-running attempt and **never gives up** — an unterminated job is queued, not lost, so the leg keeps the same `request_id` rather than abandoning the deal and paying for a second job. MAX rails the interval only, so the schedule stays representable. |
| `CAMPAIGN_CONFIG.min_gp_confidence` | `0.7` | The bar until the calibrate arm has derived one: the GP probability exploit judges against and the promote gate (`QUALIFIED → READY_TO_FIND_EMAIL`) reads. **A spend gate and nothing else** — not a quality score, and deliberately absent from the export. |
| `CAMPAIGN_CONFIG.calibration_min_band_verdicts` | `5` | Calibration verdicts each of the 8 score bands needs. Also switches the arm on: only when √N reaches 40, a pool of 1,600 or more. |
| `CAMPAIGN_CONFIG.run_hour_dollars` | `0.01786` | An hour of run time, priced as the smallest machine a run needs on its own: a 1 vCPU / 2 GiB DigitalOcean droplet ($12/month). A run peaks at ~0.8 GB. |
| `CAMPAIGN_CONFIG.round_seconds` | `15` | One round of the walk: a Lead Finder page fired and taken in. Time is the whole of a search's cost here; Lead Finder's charge (0.1 credit per lead returned, per BetterContact's docs; not measured here; `meter.SEARCH_CREDITS` records what each search reports) is not priced in. A starting value, replaced by the store's measured mean. |
| `CAMPAIGN_CONFIG.ingest_seconds_per_lead` | `0.2` | Embedding and storing one new lead. A starting value, replaced by the measured mean. |
| `CAMPAIGN_CONFIG.verdict_seconds_model` / `verdict_dollars_model` | `5` / `0.005` | One verdict by the configured model: its time, and the LLM bill for a model missing from `MODEL_PRICES` (a priced model is billed `verdict_input_tokens` / `verdict_output_tokens` at its rates). |
| `CAMPAIGN_CONFIG.verdict_seconds_agent` / `verdict_dollars_agent` | `40` / `0.05` | One verdict by a calling agent under `--agent-qualify`. A dearer verdict raises the bar. |
| `CAMPAIGN_CONFIG.qualification_n_mc_samples` | `100` | Monte Carlo samples for BALD. |
| `CAMPAIGN_CONFIG.embedding_model` | `BAAI/bge-small-en-v1.5` | FastEmbed model for 384-dim embeddings. |

**There is no spend cap setting for addresses, because the command line is the cap.** A run buys
no address unless you ask it to: `--emails` permits the paid lookup, and the `emails` unit implies it,
so a bare `find 10` buys none however many deals have queued up past the confidence gate. When you do ask, the
number you type is the budget — one credit is one verified address, so `outfind find 10 emails`
cannot cost more than ten. (Beyond that, your
own prepaid balance at the provider, which the provider enforces and this software cannot see.)
Discovery and qualification are ungated entirely: searching is billed 0.1 credit per lead returned, per BetterContact's docs; not measured here (whether to gate on
it is an open decision), and qualifying costs one call against your own LLM key.

**There is no timeout setting either**, and there should not be one. A run ends when its goal is met or
when nothing can advance — and every wait that matters is already written on the row that is waiting
(`Deal.not_before`, the doubling lookup backoff, `urllib3`'s 429 retry). A clock over the top of those
would be a second answer to a question they already answer, and a worse one: it knows nothing about
*why* the run is waiting. If you want a deadline, `Ctrl-C` (or your agent's own timeout) prints the
rows found so far and exits non-zero.

*(Gone with the sending leg: `SEND_WINDOW_*`, `MIN_SEND_INTERVAL_SECONDS`, `SEND_INTERVAL_JITTER_*`,
`WARM_*`, `COLLECT_TODAY_HORIZON_S`, `MAIL_PASS_INTERVAL_S`.)*
