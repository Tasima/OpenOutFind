# Data sources: what the code needs from a provider

OpenOutFind uses an outside data source for two different jobs:

| Job | Provider today | How tightly the code is bound to it |
|:----|:---------------|:------------------------------------|
| **Discovery**: find people who match the ICP | BetterContact **Lead Finder** (billed per lead returned: see *How a search is run*) | Tightly. `openoutfind/discovery.py` and the walk are written against Lead Finder's field names and how it matches text. There is no interface to swap it behind. |
| **Email finder**: turn a qualified lead into a work address | BetterContact (default) or Apollo (paid, one credit per verified hit) | Loosely. It sits behind a seven-name seam in `openoutfind/enrichment/provider.py`, and a new finder is one module. |

This page lists the data each job reads, so another contact or data source can be checked
against it. Every field name below is the provider's name, as it appears in the code.

## 1. The email finder

### What goes out

**Only the person's LinkedIn profile URL.** This is a decision: the less of a lead's record goes to
a third party, the better, and a URL alone resolves about 42% of the time. BetterContact accepts a
name and company and resolves more with them, but they are not sent.

- BetterContact: `POST` with `data: [{"linkedin_url": …}]` (`bettercontact._enrich_body`)
- Apollo: `people/match` with `{"linkedin_url": …}` (`apollo.start`)

### What has to come back

| Field | Required | Notes |
|:------|:---------|:------|
| email | yes | Blank means "ran, no address": the deal goes to `NO_EMAIL_FOUND` |
| verification status | yes | Only deliverable addresses are kept (`_USABLE_STATUSES`). BetterContact: `valid`, `deliverable`, `catch_all_safe`. Apollo: `verified`. Anything else is a miss |
| first name, last name | optional | Written to the lead on a hit and exported for a sequencer's `{{first_name}}`. The code never splits a full name itself, because a wrong guess lands in someone's cold email |
| credit balance | yes | `credit_balance()`, shown by `status`. A balance that cannot be read raises `ProviderUnavailable`, which is reported as unknown, never as zero |

BetterContact's response fields are `contact_email_address`, `contact_email_address_status`,
`contact_first_name` and `contact_last_name`. Apollo's are `email`, `email_status`, `first_name`
and `last_name`. Apollo also returns a placeholder address (`email_not_unlocked@domain.com`)
when the account cannot see the real one, and the code reads it as a miss.

### Adding a finder

A finder is a plain module carrying the seven names in `provider.INTERFACE` (a test holds every
shipped module to it):

| Name | What it is |
|:-----|:-----------|
| `NAME` | a short, stable lowercase slug. It is the value `OPENOUTFIND_EMAIL_FINDER` names, and the `origin` a give-back is grouped by on the hub, so do not reuse another vendor's |
| `SIGNUP_URL` | where an operator gets an account |
| `CONTRIBUTES` | may a hit be given back to the hub's shared cache? `False` if the vendor's terms forbid sharing its data, as Apollo's do |
| `is_configured()` | is there a key |
| `credit_balance()` | the remaining credits |
| `start(url)` | returns a `Lookup`: either a finished `PollOutcome` (a synchronous finder, like Apollo) or a `request_id` to poll later (an async one, like BetterContact's waterfall) |
| `poll_once(id)` | checks an async job; a synchronous finder never gets a call |

Then add the module to `provider._providers()` and give it a key in `core/config.py`. Nothing
else in the codebase names a vendor. Map the provider's HTTP refusals to the typed errors the
other finders use (401 → `provider_auth`, 402 → `provider_out_of_credits`, and so on), and refuse
a redirect rather than follow it with the key attached (FORK.md, change 4).

There is one finder per run and no fallback between finders: a miss on the chosen finder is a
miss.

## 2. Discovery (Lead Finder)

This section is the summary. [discovery-data-shape.md](discovery-data-shape.md) is the full
contract: every row field and who reads it, the request and answer schemas, how row values
come back as filter values, and what each prompt template assumes about the data.

### What a search must be able to express

A search (`core/pipeline/terms.py:Terms`) is built from four filters, `discovery.SEARCH_FIELDS`,
and turned into provider JSON in one place, `Terms.to_filters`:

| Filter | How Lead Finder matches it |
|:-------|:---------------------------|
| `lead_job_title` | every word required, in any order; stopwords dropped |
| `company_keywords` | a phrase match inside one of the employer's tags (adjacent, in order) |
| `lead_location` | `"state, country"`, parsed; the country is required |
| `lead_seniority` | one value from a fixed list of 12 |

Every search also carries an employee-count band (`company_headcount_min`,
`company_headcount_max`) that the customer's population fixes.

The search also needs:

- **Paging**: `limit` and `offset`, 200 rows a page. The code reads up to 50 pages, where the
  10,000-row reach ends.
- **A total count for the query** (`summary.leads_found`, read at offset 0). This matters more
  than it looks. The walk's model (`core/pipeline/belief.py`) uses it to estimate how many people
  each keyword reaches, and the walk uses it to know when a search has run out. A source that
  returns rows without a count cannot drive the walk as it is.

The comment block above `SEARCH_FIELDS` in `discovery.py` records the measurements behind this
table, including which other Lead Finder filters were tried and left out.

### The values the filters take

`Terms.to_filters` sends each filter as `{"include": [one value]}`, with `"exact_match": false` on
the title and the tag so a word matches inside a longer value. The values have to be in the form
the index matches:

- **Seniority** is a closed list of 12: `owner`, `founder`, `c_suite`, `partner`, `vp`, `head`,
  `director`, `manager`, `senior`, `mid-level`, `entry`, `intern` (`discovery.Seniority`, a
  `Literal`, so the LLM cannot write another). Rows must report `contact_seniority` in the same
  words, because the local match (`Terms.matches`) compares the two for equality.
- **Places** are matched in title case but reported in sentence case (`United states` comes back,
  `United States` has to go in, and `United kingdom` counts 0). `discovery.as_place` converts
  them, and keeps `and`, `of` and `the` lowercase inside a name (`Bosnia And Herzegovina` also
  counts 0).
- **Countries** are a closed, case-sensitive list of 209 names (BetterContact's taxonomy page,
  read 2026-12-18); a value with a comma goes to an address parser instead. All 54 African
  countries are on it, under spellings that differ from common use: `Côte d'Ivoire` (accent,
  lowercase *d*), `Congo` and `Democratic Republic of the Congo`, `Eswatini`, `Cabo Verde`,
  `Gambia`, `Sao Tome and Principe` (no accents) and `Tanzania`. The list is
  `discovery.COUNTRIES` (less `Other` and the comma-holding Bonaire): the written population's
  country must be on it, matched without case or accents, and `terms.place_of` sends the list's
  spelling. Until 2026-12-18 the country was title-cased instead, which sent `Côte D'Ivoire`, and
  in composed searches `Guinea-bissau`, `Timor-leste` and three more names that count 0.
  [integration-evaluation.md](integration-evaluation.md) has the 54 African values.

An unknown value is the dangerous case. Lead Finder does not reject it: it returns an empty page
with a count of 0, so the walk marks the search dead (see below), and every search holding the
same terms with it. A source built to replace it should reject an unknown value loudly instead.

### How a search is run

The call is asynchronous (`bettercontact.search_and_poll`):

1. `POST` to `/api/v2/lead_finder/async` with `{"filters", "limit", "offset"}`. The answer
   carries a `request_id` (or `id`); one with neither is read as an outage.
2. `GET …/{request_id}`: the first poll after the store's measured ready time, then once a second,
   until `status` is `"terminated"`. A search not finished after 300 s is read as an outage.
3. The finished body is `{"leads": [rows], "summary": {"leads_found": N}}`, with
   `credits_consumed` and `credits_left` at the top level or under `summary`.

The time from the submit to the ready poll is recorded (`meter.SEARCH_READY_SECONDS`) and becomes
part of what a search costs in the judge-or-search decision. A synchronous source fits this as
it is: it would just record a short ready time.

Every request to BetterContact passes a per-process budget of 15 a minute
(`bettercontact.REQUESTS_PER_MINUTE`), a share of the key's 100 a minute; a custom source's
requests take no place in it (FORK.md change 32). The key rides in `X-API-Key`.

**A search is not free.** BetterContact's API docs (read 2026-12-18) bill Lead Finder 0.1 credit
per lead returned, each page billed on its own, and nothing for a search that matches nobody. The
finished body also carries `credits_consumed` and `credits_left`. `discovery.search` reads both,
and the walk records the first as `meter.SEARCH_CREDITS` and `SEARCH_CREDITS_PER_LEAD`. Nothing
gates on them yet. An account with no plan gets 10 searches of at most 25 leads, counted on every
call, and then the 422 that `bettercontact._QUOTA_SPENT` reads as `provider_out_of_credits`.
Credits do not lift it: on 2026-12-21 an account holding 50 credits and no plan got that 422 on
its first search, at no charge ([discovery-data-shape.md](discovery-data-shape.md) §11). A
balance under 0.1 is a 402, and a poll that answers 404 can mean the search was dropped for lack
of credit, so the code reads the balance then (`bettercontact._vanished_search`). None of this was
measured here: the account checked on 2026-12-18 had no plan and its free searches were spent.
The code still prices a search at its time alone (`core/ml/calibration.py:search_cost`).
`credit_balance()` keeps the balance as a float, so a 0.1-credit charge shows in `status`.

### What an answer means

The walk reads each outcome as a fact about the search, so a replacement has to give the same
answers in the same cases:

| The source answers | The walk reads it as |
|:-------------------|:---------------------|
| Rows, with a count at offset 0 | A page. The count is trusted **only at offset 0**: past the end of a result set Lead Finder reports 0 |
| An empty page 1 and a count of 0, or no count at all | Nobody matches. The search is **dead**, and so is every search holding all its terms (`Terms.holds_all_of`). The source must give a true 0 here and nothing else |
| An empty page and a count above 0 | A transport glitch. Nothing is recorded and the search can be fired again |
| An empty page, a page at or past the count, or page 50 | The bottom of that search. It is not paged again |
| 401 | `provider_auth`. The run ends |
| 402, or a 4xx whose body says the quota or plan is used up (`bettercontact._QUOTA_SPENT`; Lead Finder sends a 422 for this) | `provider_out_of_credits`. The run ends. Reading it as a refused search would mark every search dead |
| 404 on a poll | From Lead Finder, the balance is read (`_vanished_search`): under one lead's 0.1 credit it is `provider_out_of_credits` and the run ends; otherwise, or if the balance can't be read, an outage. From a custom source (`OPENOUTFIND_LEAD_FINDER_URL`), an outage, and no balance is read, so its key never reaches BetterContact. Never `provider_rejected` |
| Any other 4xx | `provider_rejected`. That one search is dead |
| 429 | Retried with backoff (`bettercontact._RETRY`); `provider_rate_limited` once the retries run out |
| A redirect | Refused, so the key is not sent to another host |
| A network failure, a 5xx, a poll past 300 s, or a submit with no request id | An outage. Nothing is recorded |

### What each result row must carry

| Purpose | Fields |
|:--------|:-------|
| **Identity** | `contact_linkedin_profile_url`. This is the key for everything: dedupe in the store, the hub cache, `--exclude`, `--labels` and the email finder. A row without it is dropped |
| **The text the qualifier reads and embeds** (`TEXT_FIELDS`) | `contact_headline`, `contact_industry`, `contact_job_title`, `company_name`, `contact_seniority`, `company_industry`, `contact_location_state`, `contact_location_country` |
| **Matching searches locally** (`SOURCE_FIELDS`, kept on `Lead.source_fields`) | `contact_job_title`, `company_keywords`, `contact_location_state`, `contact_location_country`, `contact_seniority` |
| **The person** (`PERSON_FIELDS`) | `contact_full_name`, `contact_job_title` |
| **The employer** (`COMPANY_FIELDS`, `COMPANY_SIZE_FIELDS`) | `company_name`, `company_domain`, `company_employees_range_start`, `company_employees_range_end` |
| **The company record shared with the hub** (`COMPANY_RECORD_FIELDS`, keyed on `company_linkedin_url`) | `company_industry`, `company_keywords`, `company_description`, `company_head_quarters_city`, `company_head_quarters_country`, plus the employer fields above |

`contact_headline` matters most. It is the one field that really differs from person to person,
so it carries most of the signal the qualifier and the GP rank on, and a row without one is
dropped (`is_live_profile`). The other text fields are short categories.

Changing `TEXT_FIELDS` moves the embedding space, so every stored lead must be re-embedded.

### The shape of the row values

- `company_keywords` is a **list** of tags, one per item. The local match needs the tags apart,
  because a tag filter matches a phrase inside one tag. `source_fields_for` stores them joined
  with `", "`, and the matcher splits them again.
- `contact_headline` must hold at least one letter, or the row is dropped (`is_live_profile`).
- The employer is filed under `company_domain`, lowercased, or `name:<company_name>`, lowercased,
  when there is no domain (`company_key_for`). `OPENOUTFIND_MAX_PER_COMPANY` counts fits by that
  key, and a placeholder name such as "Self employed" is no employer at all
  (`crm/models/company.py:PLACEHOLDER_NAMES`).
- `contact_location_country` on each row is also a **compliance gate**: a person whose own country
  is in the EEA, the UK or Switzerland is never shared with the hub, whatever country the page was
  searched in (`geo.names_eea_country`). A source that leaves it blank changes what is shared.

## 3. Assumptions a new source would break

- **Text matching.** The walk counts which stored people a search would return, without asking
  the provider (`Terms.matches`). It does that with analyzers copied from Lead Finder's
  (`core/pipeline/analyzers.py`): ICU word splitting, no stemming (`manager` is not `managers`),
  title stopwords dropped, a hyphen handled differently in titles and tags, and no way to AND two
  tags. A source that matches differently (stemming, query syntax, AND-able tags) would quietly
  make the local count disagree with what the provider returns.
- **The LinkedIn URL as the key.** A source keyed on an email, a provider ID or a name would touch
  every layer that dedupes or looks a person up.
- **A stapled company record.** Lead Finder fuzzy-matches the employer, so `company_description`
  and `company_keywords` are left out of the embedding and out of what is shared about a person.
  A source with accurate company data would not hurt anything, but those exclusions would no
  longer be needed.
- **Numbers tuned to Lead Finder.** The page size of 200 and the 50-page limit
  (`core/models.py:PAGE_SIZE`, `LAST_PAGE`) come from Lead Finder's 250-row refusal and its
  index's 10,000-row reach. The request budget is a share of BetterContact's rate limit. The
  keyword-count prompts (`keyword_guess.COUNTS_MEAN`) tell the LLM the market is everyone on
  LinkedIn in the customer's country, because that is what a Lead Finder search counts. A source
  covering a different population needs that wording changed, or the walk's prior is wrong.

## 4. Swapping a source

- **Only the email finder:** write one module that takes a LinkedIn URL and returns an email, a
  verification status and, ideally, first and last name, and wire it in as above.
- **Discovery:** the cheapest route is an adapter that speaks Lead Finder's API: it takes the
  four filters and the headcount band in the values above, matches text the way section 3
  describes, returns rows under the field names and value shapes above, pages by
  `limit`/`offset`, reports a total count at offset 0, and answers empty pages and refusals as
  the table in *What an answer means* expects. Then the walk, the qualifier and the export run
  unchanged. Without the four filter types, the search model in `walk.py`, `compose.py` and
  `belief.py` needs reworking, not just the client. Without a total count the walk still runs,
  but on its prior alone, and an empty page 1 always reads as dead
  ([discovery-data-shape.md](discovery-data-shape.md) §8 has the detail, and §9 what each prompt
  template would need changed).
- **Pointing discovery at the adapter** (FORK.md change 30): `OPENOUTFIND_LEAD_FINDER_URL` is its
  submit URL (the polls go to `<url>/<request_id>`) and `OPENOUTFIND_LEAD_FINDER_KEY` the key it
  checks in `X-API-Key`. The URL must be `https://`, or `http://` to `localhost`, `127.0.0.1` or
  `[::1]`, with no query or fragment, else `bad_config` (`discovery.lead_finder_url`). The two
  come together: with either set, readiness asks for both instead of
  `OPENOUTFIND_BETTERCONTACT_API_KEY` (`config.discovery_fields`), the walk sends the custom key
  to the custom URL only (`config.discovery_key`), and the BetterContact key never goes there.
  Discovery counts as configured with the BetterContact key or with the pair
  (`config.discovery_configured`, read by `discover.discover`). `check_ready` logs
  `discovery: custom source <host>`. The paid email lookup is unchanged and still needs its own
  finder key. The adapter's requests take no place in BetterContact's request budget
  (`bettercontact._budgeted`, FORK.md change 32), so its searches go at the poll's own pace; a
  429 from it is still backed off. Its refusals name it, `the custom discovery source (<host>)`,
  under the same error types as BetterContact's (`bettercontact._provider_for`, FORK.md change
  33).
- **Nothing reaches the hub while a custom source is set.** With `OPENOUTFIND_LEAD_FINDER_URL` set,
  `discover.harvest` stores the rows and calls neither `share_profiles` nor `share_companies`,
  whatever `OPENOUTFIND_HUB_URL` says (`discovery.is_custom_source`, read from the environment
  inside `harvest`). Lead Finder's pages are still shared, under the gates in
  [discovery-data-shape.md](discovery-data-shape.md) §10. The address lookup is covered too
  (FORK.md change 31): `contacts.service.hub_enabled` is false while the URL is set, exactly as
  under `OPENOUTFIND_HUB_URL=off`, so `resolve` never asks the hub by a lead's LinkedIn URL,
  `contribute` gives nothing back and no operator email is registered. That holds for a lead
  BetterContact found before the switch too, since a lead keeps no record of its source; the
  paid finder answers every lookup alone.
