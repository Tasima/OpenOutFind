# The discovery data shape: what a source must accept and return

Discovery is the one leg with no seam. `openoutfind/discovery.py`, the walk
(`core/pipeline/`) and every prompt that writes or prices a search are built on BetterContact
**Lead Finder**: its field names, the values it takes, how it matches text, and what its
answers mean. This page is the full contract. A source, or an adapter in front of one, that
meets it lets the walk, the qualifier, the export and the hub give-back run unchanged.

[data-sources.md](data-sources.md) is the short version and also covers the email finder.
[integration-evaluation.md](integration-evaluation.md) (Q3) sketches a discovery seam and
checks candidate sources. Every name below is the code's own, read on 2026-12-21.

## 1. The contract on one page

| Part | What the repo needs |
|:-----|:--------------------|
| **Entry point** | `discovery.search(api_key, filters, limit, offset, first_poll_s) -> Fetched` (`discovery.py`). It is called from worker threads (`walk._fire_all`), so it must be thread-safe and quiet: API calls only, no database, no logging |
| **Request** | A filter dict in exactly the shape `Terms.to_filters` writes (§3): up to four filters, `lead_job_title`, `company_keywords`, `lead_location` and `lead_seniority`, plus `company_headcount_min`/`_max`, with `limit` 200 and `offset` a multiple of 200 |
| **Answer** | `Fetched(Page(leads, leads_found), ready_seconds, credits_consumed, credits_left)` (§4). `leads_found` is the query's total, read only at offset 0 |
| **Rows** | Dicts under Lead Finder's field names (§5). `contact_linkedin_profile_url` and a `contact_headline` with a letter in it are the minimum for a row to be kept |
| **Refusals** | Raised as `BetterContactUnavailable` with an `ErrorType` (§4.3). `walk._fire_all` catches that class by name |

The invariants an adapter has to keep:

1. **Match text the way the local matcher does** (`core/pipeline/analyzers.py`, §3.2). The walk
   counts which stored people a search would return without asking the source; if the two
   disagree, every page is mis-scored.
2. **A row value must also work as a filter value** (§6). The walk builds later searches from
   what rows report: title words, whole tags, states, the country and the seniority.
3. **Give a true count at offset 0**, and a true 0 only when nobody matches (§4.2, §8).
4. **Reject an unknown filter key loudly.** Lead Finder drops one silently and returns
   unfiltered rows, which reads as success.
5. **An unknown filter value should be refused too.** Lead Finder answers it with an empty page
   and a count of 0, so the walk marks the search, and every search holding all its terms,
   dead for good.
6. **Key every person on a stable LinkedIn profile URL**, in one form (§7).
7. **Page by `limit`/`offset`**, 200 rows a page, to at least 10,000 rows (page 50).
8. **Report the employer's LinkedIn size band and tags** on each row (§5). The verdict and the
   local tag match read them.
9. **Report places in the same country names the filter takes** (§3.3, §6).
10. **Report a seniority in the filter's 12 words**, or none (§3.4, §11).

## 2. Where a row goes

```
Terms.to_filters ─► discovery.search ─► bettercontact.search_and_poll (POST, poll)
                                         │
                       Fetched(Page(leads, leads_found), ready, credits)
                                         │
walk._take_in ── refusals, dead, transport artifact, Page row (rows, number, round)
                                         │
discover.harvest ── is_live_profile, company cap (company_key_for)
     ├─ db.leads.store_rows ─► crm.Lead  (profile_url, profile_text, embedding,
     │                                    source_fields, country_code, full_name, job_title,
     │                                    company_linkedin_url)
     │                       ─► crm.Company (key, name, domain, employees_min/max)
     ├─ core.PageLead (page ↔ lead)
     ├─ contacts.service.share_profiles  (SHARED_FIELDS + vector)    ─► hub
     └─ contacts.service.share_companies (COMPANY_RECORD_FIELDS)     ─► hub
```

What each consumer reads afterwards:

| Consumer | Reads | Code |
|:---------|:------|:-----|
| GP embedding (FastEmbed, 384-d) | `profile_text` = `TEXT_FIELDS` joined, lowercased | `discovery.profile_text_for`, `store_rows` |
| LLM verdict | `profile_text`, `job_title`, `Company.name`, the size band, `contact_location_state/country`, `company_keywords` | `qualify.verdict_fields`, `qualify_lead.j2` |
| Local match and people index | `Lead.source_fields` (`SOURCE_FIELDS`) | `Terms.matches`, `store_snapshot.index_terms` |
| The walk's vocabulary | the fits' title words and whole tags; every stored person's state | `search_arms.Frontier.load_vocabulary`, `store_snapshot.People` |
| Belief model | `Search.leads_found` (the count), and the people each page brought | `belief.py`, `store_snapshot.fired_searches` |
| Company cap and grouping | `Company.key` (domain, or `name:<name>`); the tag list for people with no company | `company_cap.py`, `store_snapshot.company_key` |
| Export (CSV / JSON Lines) | `full_name`, `job_title`, `Company.name/domain/employees_*`, `profile_text`, `source_fields`, `profile_url`, `Lead.company_linkedin_url` (JSON only) | `core/export.py:lead_record` |
| Hub give-back | `SHARED_FIELDS`, `COMPANY_RECORD_FIELDS`, `company_linkedin_url`, `contact_location_country` | `contacts/service.py` |

`Lead.country_code` is not read from the row. It is the market's ISO code, stamped from the
initial population (`Search.country_code`), because Lead Finder rows carry no ISO code.

## 3. The request

### 3.1 The body

`walk._fire_all` sends, for each arm:

```json
{
  "filters": {
    "company_headcount_min": 1,
    "company_headcount_max": 50,
    "lead_job_title":   {"include": ["head procurement"], "exact_match": false},
    "company_keywords": {"include": ["coffee roasting"],  "exact_match": false},
    "lead_location":    {"include": ["California, United States"]},
    "lead_seniority":   {"include": ["director"]}
  },
  "limit": 200,
  "offset": 0
}
```

- Every key except the headcount pair is optional. A search holds a title or a seniority, and
  never a tag without a title (`Terms.is_legal`).
- The headcount band is always sent. It is the initial population's band (`InitialPopulation`,
  default 1–10,000), copied onto every `Search` row and never varied (`walk._shape`).
- Each `include` list holds **exactly one value**. Two values OR on every field in Lead Finder,
  and the code never sends two.
- Title words are sent sorted, joined by spaces (`" ".join(sorted(self.title))`). The tag
  phrase keeps its word order.
- `limit` is `PAGE_SIZE` (200; Lead Finder refuses 250 with a 422). `offset` is
  `(page − 1) × 200`, from page 1 to `LAST_PAGE` = 50 (`core/models.py`). The code never sends
  `max_leads`: Lead Finder reports `leads_found` as the rows returned when it is set.

### 3.2 How each field must match

These are the measured Lead Finder rules (the probe table above `discovery.SEARCH_FIELDS`). The
local matcher copies them (`analyzers.py`), so a source must match the same way.

| Filter | Match | Analyzer (`analyzers.py`) |
|:-------|:------|:--------------------------|
| `lead_job_title` | Every word required, any order. `and`/`or` are words, never operators. Stopwords (Elasticsearch `_english_`, `STOPWORDS`) are dropped, so a title of stopwords alone matches nobody | `query_title_words` on the search; `title_words` on the row, which also adds the joined form of a hyphenated word (`co-founder` = `co founder` = `cofounder`) |
| `company_keywords` | One phrase inside **one** of the company's tags: adjacent, in order, case-insensitive, punctuation stripped, stopwords kept. Two tags can never be ANDed | `phrase_words`, `company_tags`, `holds_phrase` |
| `lead_location` | `"State, Country"` or `"Country"`, parsed, case-insensitive. The country is required: `"California"` alone counts 0 | `split_place` |
| `lead_seniority` | One whole value from a closed list of 12, case-insensitive | Equality after `.strip().lower()` |

What every field shares:

- **No query syntax.** `AND`, `OR`, `+`, `&&`, `*` and quotes are never operators.
- **No stemming.** `manager` is not `managers`, and `roaster` is not `roasters`.
- **Word splitting** is ICU's Unicode rules (UAX #29, via `icu4py`), with measured rules on top:
  - a straight apostrophe, a dot or an underscore joins (`c.e.o` = `ceo`);
  - a curly apostrophe splits;
  - a Thai, Lao, Burmese or Khmer run is one word;
  - each Chinese character is a word.
- **Hyphens.** A hyphen splits a title word, and the joined form also matches. In a tag it only
  splits (`e-commerce` = `e commerce`, but not `ecommerce`).
- **Casing** is Python's `str.lower` (`İşletme` and `işletme` differ).

A source with stemming, query syntax or tags that can be ANDed would make the local count
disagree with the source's own. It needs its own `analyzers` module, measured against its live
counts the way `discovery.py` records Lead Finder's.

### 3.3 The place

- **The country** must be one of `discovery.COUNTRIES`: BetterContact's taxonomy, 209 names less
  `Other` and the comma-holding Bonaire, matched exactly and case-sensitively. The written
  population's country is validated against it (`InitialPopulation._listed_country`, folded with
  `_folded`), and `terms.place_of` always sends the list's spelling (`Côte d'Ivoire`,
  `Timor-Leste`, `U.S. Outlying Islands`).
- **A state** is title-cased by `discovery.as_place`, with `and`, `of` and `the` kept lowercase
  after the first word (`Bosnia And Herzegovina` counts 0). Lead Finder reports places in
  sentence case (`United states`) but matches them in title case, so row values are never sent
  back verbatim.
- A value holding a comma other than the `State, Country` separator goes to Lead Finder's
  address parser. `split_place` cuts at commas too.

### 3.4 The seniority

`discovery.Seniority` is a `Literal`, so structured output cannot produce anything else:
`owner`, `founder`, `c_suite`, `partner`, `vp`, `head`, `director`, `manager`, `senior`,
`mid-level`, `entry`, `intern`.

The vocabulary offers all 12 to every composed search (`load_vocabulary`), and `Terms.matches`
compares a row's `contact_seniority` to the filter value for equality after lowercasing.

### 3.5 Filters measured and left out

These are not in the contract, and a source does not need them:

- `lead_industry` (inert);
- `lead_function` and `lead_department` (the same field; it has no source on a row);
- `company_industry` (closed and case-sensitive; it narrows to neighbours);
- `company_description` (the same index as `company_keywords`);
- `company_name` (ignored).

`company_linkedin_url` probably exists as a filter (it is how the hub's company index would page
a company's staff), but it is unprobed and unused.

## 4. The answer

### 4.1 Transport

The answer comes from `bettercontact.search_and_poll`:

1. `POST https://app.bettercontact.rocks/api/v2/lead_finder/async` with the body above. The
   reply must carry `request_id` or `id`, otherwise it is an outage ("returned no request id").
2. `GET …/{request_id}`, first after `first_poll_s` (the store's measured mean ready time,
   `meter.SEARCH_READY_SECONDS`, 1.5 s until measured: `walk.FIRST_POLL_SECONDS`), then every
   1 s until `status == "terminated"`. After 300 s (`_POLL_TIMEOUT_S`) it is a `TimeoutError`,
   read as an outage.
3. The finished body is `{"leads": [row, …], "summary": {"leads_found": N}}`, optionally with
   `credits_consumed` and `credits_left`, at the top level or under `summary`.

Around every request:

- The key rides in `X-API-Key`, under a browser User-Agent (Cloudflare 403s a non-browser one).
- Redirects are never followed.
- Every request except `GET /account` passes a per-process budget of 15 a minute
  (`REQUESTS_PER_MINUTE`, a share of the key's 100).
- A 429 is backed off by `urllib3.Retry` (`_RETRY`: 5 attempts, factor 5, capped at 120 s,
  honouring `Retry-After` up to 120 s).

A synchronous source fits this as it is: it returns at once and reports a short ready time.

### 4.2 The page

`discovery.search` returns `Fetched`:

| Field | Meaning |
|:------|:--------|
| `page.leads` | The rows, at most `limit` |
| `page.leads_found` | `summary.leads_found` **at offset 0 only**; `None` at any other offset. Past the end of any result set Lead Finder reports 0 (at 10,100 for a huge query, at 500 for a 397-row one), so a deeper count is never read |
| `ready_seconds` | From the submit to the poll that found it ready. It is metered, and becomes part of a search's cost in judge-or-search |
| `credits_consumed`, `credits_left` | Floats, or `None` when absent or unparseable (`_credit_field`). `walk._meter_credits` records `SEARCH_CREDITS` and `SEARCH_CREDITS_PER_LEAD` and logs the balance at DEBUG. Nothing gates on them yet |

### 4.3 What each answer means to the walk

`walk._take_in` reads every outcome as a fact about the search:

| The source answers | The walk reads it as |
|:-------------------|:---------------------|
| Rows, with a count at offset 0 | A page. The count is stored on `Search.leads_found` |
| Page 1 empty, count 0 **or no count** | Nobody matches. The search is **dead**, and so is every search holding all its terms (`Terms.holds_all_of`). A source must give an empty page 1 only when nobody matches |
| Page 1 empty, count above 0 | A transport artifact (a burst once answered a 71M-lead query with nothing in 0.0 s). Nothing is recorded, and the search can be fired again |
| An empty deeper page, a page at or past the count, or page 50 | The bottom of the search (`Page.at_bottom`). It is not paged again |
| Pages that together reach the count | **Drained** (`FiredSearch.drained`). Every search holding all its terms can only re-find people, so the frontier never offers one |
| 401 | `provider_auth`. The run ends |
| 402, or a 4xx whose body matches `_QUOTA_SPENT` (`out of … requests/credits`, `upgrade your plan`; Lead Finder sends a 422) | `provider_out_of_credits`. The run ends |
| 404 on a **poll** | `_vanished_search` reads the balance (`GET /account`). Under 0.1 credit (`LEAD_CREDITS`) it is `provider_out_of_credits` and the run ends. Otherwise, or when the balance can't be read, it is `provider_unavailable` and leaves no trace. A dropped search is never `provider_rejected` |
| Any other 4xx | `provider_rejected`. That search is dead, and so is every search holding all its terms |
| 429 through all retries | `provider_rate_limited`. The run ends |
| 30x | Refused, so the key is not sent to another host. Read as `provider_unavailable` |
| Network failure, 5xx, a poll past 300 s, a submit with no id | `provider_unavailable`, an outage. Nothing is recorded |

Refusals that end the run are re-raised from `_take_in` and become the run's typed error line.

## 5. The row

Every field the code reads, by its Lead Finder name. Types are as Lead Finder sends them; the
code takes anything `str()` can render, except where noted.

| Field | Type | Need | Read by | Without it |
|:------|:-----|:-----|:--------|:-----------|
| `contact_linkedin_profile_url` | str | **required** | `store_rows` (the key), `PageLead`, hub `public_identifier`, `--exclude`, `--labels`, the email finder | The row is never stored |
| `contact_headline` | str | **required**, at least one letter | `is_live_profile`; first of `TEXT_FIELDS` | The row is dropped (~40% of Lead Finder rows, the forgotten profiles) |
| `contact_job_title` | str | strongly expected | `TEXT_FIELDS`, `SOURCE_FIELDS` (title match), `PERSON_FIELDS` → `Lead.job_title`, the title vocabulary | The person never matches a title search, and their title words never enter the vocabulary |
| `contact_industry` | str | optional | `TEXT_FIELDS` | Shorter profile text |
| `contact_seniority` | str, one of the 12 (§3.4) | optional | `TEXT_FIELDS`, `SOURCE_FIELDS` (equality) | Never matches a seniority search |
| `contact_location_state` | str | optional | `TEXT_FIELDS`, `SOURCE_FIELDS`, the place vocabulary, the verdict's location | Matches any state of its country (`Terms.matches`). Lead Finder returns a state on US rows only |
| `contact_location_country` | str, a `COUNTRIES` name in any case | strongly expected | `TEXT_FIELDS`, `SOURCE_FIELDS`, the EEA gate on sharing (`geo.names_eea_country`) | Never matches a place search, and the person is shared with the hub as if outside the EEA |
| `contact_full_name` | str | optional | `PERSON_FIELDS` → `Lead.full_name`, export `full_name` | Export names nobody until the email finder returns name parts |
| `company_name` | str | expected | `TEXT_FIELDS`, `COMPANY_FIELDS` → `Company`, company key, placeholder check | No `Company` row (unless there is a domain) |
| `company_domain` | str | optional | `COMPANY_FIELDS` → `Company.key` (lowercased) | Keyed `name:<name>` instead. A firm seen both ways becomes two rows |
| `company_industry` | str, **LinkedIn's industry label** | optional | `TEXT_FIELDS`; the brief templates name market labels (§9.5) | Shorter text, and the brief's industry labels stop helping the verdict |
| `company_keywords` | **list of str** (or one `", "`-joined string) | strongly expected | `SOURCE_FIELDS` (tag match), the tag vocabulary, the verdict's company tags, company grouping, the hub company record | Never matches a tag search. Composed searches always hold a tag, so the person never feeds one |
| `company_employees_range_start`, `_end` | int (or an int-like string) | optional | `COMPANY_SIZE_FIELDS` → `Company.employees_min/max`, the verdict's size line, export | The verdict reads "not reported" |
| `company_linkedin_url` | str, at most 200 characters | optional | Key of the hub company record (`company_records`); `company_page_for` → `Lead.company_linkedin_url`, exported as `company_linkedin_url` in the JSON record, as given with the padding removed, and dropped when `company_name` is a placeholder ("Self employed") | The employer is not shared with the hub, and the record's `company_linkedin_url` is null, so a host cannot join the person to a company by it |
| `company_description` | str | optional | Hub company record and company vector only | — |
| `company_head_quarters_city`, `_country` | str | optional | Hub company record only | — |

The field groups in `discovery.py`:

- `TEXT_FIELDS`: `contact_headline`, `contact_industry`, `contact_job_title`, `company_name`,
  `contact_seniority`, `company_industry`, `contact_location_state`, `contact_location_country`,
  in that order. `profile_text` joins the ones present with a space and lowercases them.
  Changing this list moves the embedding space, and every stored lead must be re-embedded.
- `SOURCE_FIELDS`: `contact_job_title`, `company_keywords`, `contact_location_state`,
  `contact_location_country`, `contact_seniority`. They are stored on `Lead.source_fields`, a
  list joined with `", "`.
- `SHARED_FIELDS` (to the hub): `TEXT_FIELDS` + `contact_full_name` + `company_domain`.
- `COMPANY_RECORD_FIELDS` (to the hub, keyed on `company_linkedin_url`): `company_name`,
  `company_domain`, `company_industry`, `company_keywords`, `company_description`,
  `company_employees_range_start/_end`, `company_head_quarters_city/_country`.

The value shapes that matter:

- **Tags must not hold commas.** The stored list is `", "`-joined and split again on `,`
  (`company_tags`), so a tag with a comma becomes two.
- **A placeholder employer is no employer.** `Company.is_placeholder` covers "Self employed",
  "Freelance", "None at this time" and others (`crm/models/company.py:PLACEHOLDER_NAMES`).
  Such a row gets no `Company`, no company key and no hub company record. Its people are grouped
  by their shared tag list instead (`store_snapshot.company_key`).
- **The stapled company.** Lead Finder fuzzy-matches the employer record, so
  `company_description` and `company_keywords` can describe the wrong company. That is why
  they are kept out of `profile_text`. A source with accurate company data harms nothing.
- **Column limits.** `Lead.profile_url`, `full_name` and `job_title` and `Company.name` and
  `domain` are 200 characters. `Company.key` is 255, `Lead.country_code` 2. SQLite does not
  enforce them; another database would.
- A missing or blank value means "not reported" (`discovery._clean`). Don't send placeholders
  like `"N/A"`: they become text the model reads.

## 6. Row values are filter values

The walk writes later searches out of what rows report (`search_arms.Frontier.load_vocabulary`,
`compose.as_terms`). So every row value below gets sent back to the source as a filter value,
and must be one it accepts and matches the same way:

| Row field | Becomes | Path |
|:----------|:--------|:-----|
| `contact_job_title` of fits | `lead_job_title` words | `store_snapshot.People.title_vocabulary`: words outside a hyphenated word (`standalone_title_words`), stopwords dropped |
| `company_keywords` of fits | `company_keywords` phrase | `tag_vocabulary`: each whole tag, never a phrase inside one |
| `contact_location_state` of **every** stored person in the market country | `lead_location` `"State, Country"` | `People.states_in` → `place_of` → `as_place` title-casing. Skipped where every written search names a state (`market_is_states`) |
| `contact_location_country` | compared, not sent | The country sent is the written population's, in the list's spelling. A row matches only if its country lowercased equals that spelling lowercased. No accent folding here, so `Cote d'Ivoire` on a row never matches `Côte d'Ivoire` |
| `contact_seniority` | compared, not sent | The 12 values are offered regardless. A row reporting another word never matches one |

So a source that reports a state as `NY` will be searched with `NY, United States`, and one that
reports a seniority as `Vice President` never matches `vp`. Normalize on the way in, or accept
both spellings.

## 7. Identity

- The key is the raw `contact_linkedin_profile_url`. `store_rows` dedupes on it as given,
  without normalizing.
- `--exclude` and `--labels` key on `exclude.normalize_linkedin_url`: lowercase host, no query,
  no fragment, no trailing slash, scheme kept. `--labels` stores the normalized form as
  `Lead.profile_url`.
- So a source whose URL for one person varies (a trailing slash, `?trk=…`, host case) makes two
  leads of one person, and a marked person can come back as a fresh candidate. **Send URLs
  already normalized** (`https://www.linkedin.com/in/<handle>`). That is what the tests' fixture
  rows look like; the exact form Lead Finder returns has not been recorded (§11).
- The URL also goes to the email finder as-is (BetterContact `linkedin_url`, Apollo
  `people/match`), and to the hub as `public_identifier`.
- A source keyed on anything else (an email, a vendor ID) touches every layer above.

## 8. What the count buys, and what happens without it

The count at offset 0 feeds four things:

1. **The belief model.** `belief.py` treats each counted search as a negative-binomial sample of
   `N(q)` around `log N₀ + Σ(μ_field + γ·x_t + u_t)`. Only searches with a count enter
   (`f.found is not None`).
2. **Arm sizes.** An unfired search's `N` is the estimate capped by any counted search it
   narrows (`Frontier.estimated_count`). A fired search's next page reads `found − seen`.
3. **Drained.** Pages × 200 ≥ count (`FiredSearch.drained`) closes a search and every search
   holding all its terms.
4. **Dead vs transport.** An empty page 1 with a positive count is a glitch; with 0 it is a
   corpus fact.

A source that returns rows but no count (`leads_found = None`) does not crash the walk, but it
degrades it:

- An empty page 1 always reads as **dead**: every glitch kills the search and its supersets for
  good.
- No search is ever drained, so stricter searches that can only re-find people stay on the
  frontier.
- Every size comes from the LLM's keyword guesses alone (§9.3), corrected only through the
  people pages bring. `N₀` stays at the guessed market (or `MARKET_PEOPLE`, 10M).
- The bottom still works: an empty page or page 50.

So "no count" is not a stop, but the walk then runs on its prior. That is why
integration-evaluation.md puts such sources in Tier B.

## 9. The prompt templates

Seven prompts and four customer-description files carry assumptions about the data. Each
assumption below is tied to Lead Finder or LinkedIn and would need rewording for a source that
differs.

### 9.1 `core/templates/prompts/initial_population.j2`

It writes the first `WALK_CONFIG["population"]` (4) searches as `InitialPopulation`
(`icp._population_from_llm`).

What it tells the model about the data:

- the four parts and how each matches (title words ANDed, stopwords ignored, no stemming; one
  tag phrase inside one company tag; a state by its real name; seniority from
  `{{ seniorities }}` = `LEAD_SENIORITIES`);
- that a tag is never searched without a title;
- that the country is one market country by its real name, never a region;
- the ISO code;
- the headcount band in employees.

The structured output enforces part of this. `WrittenSearch.seniority` is the `Seniority`
`Literal`. `InitialPopulation.country` must be on `COUNTRIES`, and a near miss is refused with
the closest names (`closest_countries`). `country_code` must be ISO alpha-2 and must agree with
an EEA/UK/CH country. Illegal searches are dropped (`Terms.is_legal`), and searches that analyze
to the same terms are merged.

Tied to the source:

- the seniority list;
- the country list;
- "tags … a company page lists";
- the no-stemming wording;
- the example `{title: "head procurement", tag: "coffee roasting", state: "California"}`.

`icp.FIELD_TYPES` restates the matching for the calling agent (`population_pending`), and
`skills/find-leads/references/agent-qualify.md` restates it again. All three change together.

### 9.2 `core/templates/prompts/anchor_profiles.j2`

It invents `ANCHOR_COUNT` (3) ideal profiles (`icp.generate_anchors`).

- **The profile line copies `TEXT_FIELDS`:** `headline · industry · job title · company name ·
  seniority · company industry · state or region · country`, lowercased and space-separated, so
  it embeds like a real `profile_text`. Change `TEXT_FIELDS` and this line has to change with it.
- The separate fields are `job_title`, `location_state`, `location_country` and
  `company_keywords`. `icp._as_anchor` turns them into `source_fields` through
  `source_fields_for`, under the Lead Finder names. **There is no seniority field**, so an
  anchor never matches a seniority search.
- It says the profiles must "read exactly like rows from a lead database", and that the tags are
  "the short labels LinkedIn would list".

### 9.3 `guess_market.j2` and `guess_keywords.j2`

These hold the walk's prior in plain counts (`core/pipeline/keyword_guess.py`).

- **`{{ counts_mean }}` = `keyword_guess.COUNTS_MEAN`:** "the market is everyone on LinkedIn in
  the customer's country … at companies of any size and in any job". It describes the population
  a Lead Finder search counts. A source over a different population needs this text changed, or
  every size prior is on the wrong scale.
  - Note: every search actually carries the size band, so "any size" overstates what a search
    counts. The model learns the gap (`γ`, `τ`), but the wording is loose.
- **Each keyword's meaning (`FIELD_MEANINGS`):**
  - `title`: a word in the person's job title;
  - `tag`: a whole tag on the company's LinkedIn page;
  - `seniority`: the level as LinkedIn classifies it;
  - `place`: a country, or a state inside it.
- **Keyword forms:** `title|<word>`, `tag|<phrase>`, `seniority|<value>`,
  `state|<state>|<country>`, `country|<country>`, all lowercased.
- `MARKET_PEOPLE` (10M) stands in for the market until it is guessed.
- Under `--agent-qualify` the same text rides the `keyword_guess_pending` payload, and SKILL.md
  restates it.

### 9.4 `core/templates/prompts/qualify_lead.j2`

The verdict. It reads `qualify.verdict_fields`: title, company, `Company.size_text()`, the
location (`contact_location_state, contact_location_country`), the company tags and
`profile_text`. It tells the model:

- the profile text is "the data provider's fields run together, lowercased and unlabelled, in
  this order", the `TEXT_FIELDS` order;
- the seniority is "a seniority bucket (such as "director" or "president/vice president")";
- the company tags are "LinkedIn's tags for the company the provider matched" and can be the
  wrong company;
- the size is "the employee band on the LinkedIn page of that same matched company".

Tied to the source:

- the field order;
- the stapled-company warning;
- "LinkedIn" for the tags and the band;
- the seniority example. "president/vice president" is not one of the 12 filter values; see §11.

The `qualify_pending` payload (`qualify._candidate_payload`) and agent-qualify.md restate the
same.

### 9.5 The briefs: `templates/{company,person,channel,public}/brief.j2` and `templates/infer.j2`

These write the judging rules (`core/pipeline/brief.py`). Each one tells the writer that the
reader "sees only the person's profile (their headline, title, company and location)".

- `company`, `channel`, `public` and `infer` ask for **the LinkedIn industry label** the buyers
  are filed under: "Food and Beverage Manufacturing", "Advertising Services",
  "IT Services and IT Consulting", "Primary and Secondary Education", "Government
  Administration". These help only because `company_industry` on a row is LinkedIn's label. A
  source with its own industry taxonomy makes those labels wrong.
- `public` adds that "a public body's own page rarely lists the tags a company's does": a source
  thin on tags starves the tag axis for public buyers, and composed searches always hold a tag.
- `person` lists no companies, because the practice is the person, and leans on the headline.

### 9.6 The customer description files: `templates/<shape>/description.txt`

These are what the operator fills in, not prompts, but they promise things about discovery:

- "One country. A run searches one market country" (all four);
- "every candidate is a LinkedIn profile" (`person`);
- "language is not a searchable field" (`person`);
- describe companies "in the words its own page would use", not an industry label (`company`);
- LinkedIn's industry labels for public bodies (`public`).

### 9.7 What a different source would change in the prompts

| Source differs in | Change |
|:------------------|:-------|
| Seniority vocabulary | `discovery.Seniority` (prompts and schema follow), `FIELD_MEANINGS["seniority"]`, the `qualify_lead.j2` example, agent-qualify.md |
| Country list or place form | `discovery.COUNTRIES`, `as_place`, `place_of`, the `initial_population.j2` country line, `InitialPopulation.country`'s description |
| Matching (stemming, AND-able tags) | The title and tag lines in `initial_population.j2`, `FIELD_TYPES`, `FIELD_MEANINGS`, agent-qualify.md, and `analyzers.py` |
| Population counted | `COUNTS_MEAN`, `MARKET_PEOPLE` |
| Industry taxonomy | The industry-label examples in four brief templates, `public/description.txt` |
| Row fields in the text | `TEXT_FIELDS`, `anchor_profiles.j2`'s line, `qualify_lead.j2`'s order sentence, then re-embed every lead |
| Company data accuracy | The stapled-company sentence in `qualify_lead.j2` (it can go) |

## 10. Cost, rate and sharing

- **Billing.** BetterContact bills Lead Finder 0.1 credit per lead returned (its docs, not
  measured here), and nothing for an empty search. An account with no plan gets 10 searches of
  at most 25 leads. **Lead Finder is gated on the plan, not the balance** (measured 2026-12-21,
  §11): an account holding 50 credits but no plan, its free searches spent, is refused every
  search with the quota 422, so a balance read is no proof a search can run. The walk still prices a search at its wall time alone
  (`calibration.search_cost`); whether to add credits is an open decision. `credit_balance()`
  reads `GET /api/v2/account` → `credits_left` as a float.
- **Rate.** 15 requests a minute per process (§4.1). A search costs about three requests (a
  submit and one or two polls). A round of 4 is about 12. The budget is BetterContact's alone:
  a custom source's requests take no place in it (below).
- **Sharing.** `discover.harvest` gives every Lead Finder page to the hub (`share_profiles`,
  `share_companies`) whenever a hub token is in hand. **A custom source's pages are never
  shared** (FORK.md change 30): with `OPENOUTFIND_LEAD_FINDER_URL` set, `harvest` stores the
  rows and calls neither sharer, whatever `OPENOUTFIND_HUB_URL` says. The switch is the URL
  itself (`discovery.is_custom_source`, read from the environment inside `harvest`, so no caller
  can forget it), not a per-source `SHARES_PAGES` flag: any custom source is treated as one whose
  terms forbid sharing.
- **The rest of the hub is off too** (FORK.md change 31). `contacts.service.hub_enabled` is
  false while `OPENOUTFIND_LEAD_FINDER_URL` is set, as under `OPENOUTFIND_HUB_URL=off` (change
  22): `resolve` never asks the hub for an address by a lead's `profile_url`, `contribute`
  gives nothing back, no operator email is registered and `status` shows the hub `off`. A lead
  keeps no record of which source found it, so this covers the whole run, not the source's
  leads alone. `harvest`'s own guard stays, so a change to that switch cannot start sharing a
  custom source's pages.
- **What gates the sharing of Lead Finder's pages.**
  - Off when the operator is in the EEA/UK/CH.
  - Off when the page was searched in the EEA/UK/CH, or in no named country.
  - Off for any person whose own `contact_location_country` names an EEA/UK/CH country.

  A source that leaves the row country blank changes what is shared.
- **The gate to discovery: the BetterContact key, or a custom source's URL and key.**
  `discover.discover` returns at once unless `config.discovery_configured`: either
  `OPENOUTFIND_BETTERCONTACT_API_KEY`, or `OPENOUTFIND_LEAD_FINDER_URL` with
  `OPENOUTFIND_LEAD_FINDER_KEY`. The pair comes whole: once either half is set, readiness asks
  for both, under its `bettercontact` group, in place of the BetterContact key
  (`config.discovery_fields`; `REQUIRED_DISCOVERY_FIELDS` or `REQUIRED_CUSTOM_DISCOVERY_FIELDS`).
  The walk sends the custom key to the custom URL only, and the BetterContact key to Lead Finder
  only (`config.discovery_key`), so neither key reaches the other's host. The URL must be
  `https://`, or `http://` to `localhost`, `127.0.0.1` or `[::1]`, with no query or fragment
  (`discovery.lead_finder_url`, the hub URL's rule), else `bad_config` at `check_ready`, which
  logs `discovery: custom source <host>`. A trailing `/` is dropped, since the poll appends
  `/<request_id>`.
- **How a custom source is called.** `walk.run_round` passes the URL to `discovery.search` as
  `url=` (default `LEAD_FINDER_URL`; §1's signature gains that keyword), read in the main
  thread. The transport is §4.1 less its budget: the same submit and poll, `X-API-Key`, no
  redirects and the 429 backoff, but **not the 15-a-minute budget**, which is a share of
  BetterContact's limit and counts only requests to BetterContact's domain
  (`bettercontact._budgeted`, FORK.md change 32). A custom source's searches go at the poll's
  own pace, about one request a second each; a source that needs slowing answers 429, which is
  backed off as BetterContact's is. One answer in §4.3 differs: **a 404 on a poll is
  `provider_unavailable` and no balance is read.** `_vanished_search` runs only for
  `LEAD_FINDER_URL`, so `GET /account` never carries a custom key to BetterContact. Other
  refusals keep their types, and their messages name the source by host,
  `the custom discovery source (<host>)` (`bettercontact._provider_for`, FORK.md change 33).

## 11. Gaps this page closed, and what is still unmeasured

Corrected in [data-sources.md](data-sources.md) on 2026-12-21:

- A 404 on a poll is not `provider_rejected`. It reads the balance (§4.3).
- The balance is a float, not floored.
- `credits_consumed` and `credits_left` are read and metered.
- The answer table now covers a poll timeout, a missing request id, and an empty page 1 with
  **no** count, which reads as dead.
- `COMPANY_RECORD_FIELDS` includes `company_industry` and `company_keywords`.

Corrected in `docs/openoutfind-repo.drawio`: Lead Finder was labelled "free".

Not written down anywhere before this page:

- the round trip from row value to filter value (§6);
- the URL normalization gap between `store_rows` and `--labels`/`--exclude` (§7);
- the column limits (§5);
- what a missing count degrades, rather than breaks (§8);
- that an adapter must raise `BetterContactUnavailable` and sits behind the BetterContact key
  (§1, §10);
- that anchors carry no seniority (§9.2);
- each prompt's tie to the source (§9).

**Measured 2026-12-21: credits do not unlock Lead Finder.** A probe of nine small searches (at
most 58 rows, capped at 10 credits) was written to settle the questions below. `GET /account`
read a balance of 50 credits, and the first search (title `vice president`, US, `limit` 10) came
back as HTTP 422, "You are out of free lead finder requests. Please upgrade your plan to continue
using this feature." The balance read 50 again afterwards: the refusal cost nothing. So on an
account with no plan, Lead Finder is closed whatever the balance, and `status` can show credits
while every search fails with `provider_out_of_credits`. The rest of the probe did not run.

**Still unmeasured.** Each needs a live probe on an account with a Lead Finder plan:

1. **Which seniority words rows carry.** The filter takes the 12 values. The test fixtures report
   `Head`, `Founder` and `director`, and `Terms.matches` compares for equality. But
   `qualify_lead.j2` and a fixture in `tests/core/pipeline/test_brief.py` show "president/vice
   president" inside `profile_text`, which suggests rows may report LinkedIn's longer labels. If
   so, no row ever matches a seniority search locally, and seniority lifts are learned from
   counts alone.
2. **The headcount filter semantics.** Does a company match when its LinkedIn band overlaps
   `company_headcount_min..max`, or only when it sits inside it?
3. **The profile URL form Lead Finder returns** (trailing slash, `www`, query), which decides
   whether §7 bites today.
4. **State filters outside the US.** `Bali, Indonesia` filters (15 against the country's 158),
   but rows carry a state only in the US, so the local match lets every Indonesian row through a
   state search.
5. **`company_linkedin_url` as a filter** (§3.5), the hybrid integration-evaluation.md suggests.

## Appendix A. JSON Schema: the request body

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Lead Finder search request, as OpenOutFind sends it",
  "type": "object",
  "required": ["filters", "limit", "offset"],
  "additionalProperties": false,
  "properties": {
    "limit":  {"const": 200},
    "offset": {"type": "integer", "minimum": 0, "maximum": 9800, "multipleOf": 200},
    "filters": {
      "type": "object",
      "required": ["company_headcount_min", "company_headcount_max"],
      "additionalProperties": false,
      "properties": {
        "company_headcount_min": {"type": "integer", "minimum": 1},
        "company_headcount_max": {"type": "integer", "minimum": 1},
        "lead_job_title": {
          "type": "object", "additionalProperties": false,
          "required": ["include", "exact_match"],
          "properties": {
            "include": {"type": "array", "minItems": 1, "maxItems": 1,
                        "items": {"type": "string", "description": "title words, space-joined, sorted, any order matches"}},
            "exact_match": {"const": false}
          }
        },
        "company_keywords": {
          "type": "object", "additionalProperties": false,
          "required": ["include", "exact_match"],
          "properties": {
            "include": {"type": "array", "minItems": 1, "maxItems": 1,
                        "items": {"type": "string", "description": "one phrase, matched adjacent and in order inside one company tag"}},
            "exact_match": {"const": false}
          }
        },
        "lead_location": {
          "type": "object", "additionalProperties": false, "required": ["include"],
          "properties": {
            "include": {"type": "array", "minItems": 1, "maxItems": 1,
                        "items": {"type": "string", "description": "'Country' or 'State, Country'; Country from discovery.COUNTRIES"}}
          }
        },
        "lead_seniority": {
          "type": "object", "additionalProperties": false, "required": ["include"],
          "properties": {
            "include": {"type": "array", "minItems": 1, "maxItems": 1,
                        "items": {"enum": ["owner", "founder", "c_suite", "partner", "vp", "head",
                                           "director", "manager", "senior", "mid-level", "entry", "intern"]}}
          }
        }
      },
      "dependentRequired": {"company_keywords": ["lead_job_title"]},
      "anyOf": [{"required": ["lead_job_title"]}, {"required": ["lead_seniority"]}]
    }
  }
}
```

## Appendix B. JSON Schema: the finished answer and one row

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Lead Finder finished search, as OpenOutFind reads it",
  "type": "object",
  "required": ["status", "leads"],
  "properties": {
    "status": {"const": "terminated"},
    "summary": {
      "type": "object",
      "properties": {
        "leads_found": {"type": "integer", "minimum": 0, "description": "read at offset 0 only; 0 only when nobody matches"},
        "credits_consumed": {"type": ["number", "string"]},
        "credits_left": {"type": ["number", "string"]}
      }
    },
    "credits_consumed": {"type": ["number", "string"]},
    "credits_left": {"type": ["number", "string"]},
    "leads": {"type": "array", "maxItems": 200, "items": {"$ref": "#/$defs/row"}}
  },
  "$defs": {
    "row": {
      "type": "object",
      "required": ["contact_linkedin_profile_url", "contact_headline"],
      "properties": {
        "contact_linkedin_profile_url": {"type": "string", "maxLength": 200, "description": "the key; send normalized"},
        "contact_headline": {"type": "string", "pattern": "[^\\W\\d_]", "description": "must hold a letter"},
        "contact_full_name": {"type": "string", "maxLength": 200},
        "contact_job_title": {"type": "string", "maxLength": 200},
        "contact_industry": {"type": "string"},
        "contact_seniority": {"type": "string", "description": "one of the 12 filter values, any case"},
        "contact_location_state": {"type": "string", "description": "must work as the State of a lead_location filter"},
        "contact_location_country": {"type": "string", "description": "a discovery.COUNTRIES name, any case, accents kept"},
        "company_name": {"type": "string", "maxLength": 200},
        "company_domain": {"type": "string", "maxLength": 200},
        "company_industry": {"type": "string", "description": "LinkedIn's industry label"},
        "company_keywords": {"oneOf": [{"type": "array", "items": {"type": "string", "pattern": "^[^,]*$"}},
                                       {"type": "string", "description": "', '-joined tags"}]},
        "company_employees_range_start": {"type": ["integer", "string", "null"]},
        "company_employees_range_end": {"type": ["integer", "string", "null"]},
        "company_linkedin_url": {"type": "string"},
        "company_description": {"type": "string"},
        "company_head_quarters_city": {"type": "string"},
        "company_head_quarters_country": {"type": "string"}
      }
    }
  }
}
```

## Appendix C. One worked pair

The request is the body in §3.1. A finished answer that meets the contract (the row is the
fixture in `tests/contacts/test_service.py`, with the size band and tag list added):

```json
{
  "status": "terminated",
  "summary": {"leads_found": 1874},
  "credits_consumed": 20.0,
  "leads": [{
    "contact_linkedin_profile_url": "https://www.linkedin.com/in/jane-doe",
    "contact_full_name": "Jane Doe",
    "contact_headline": "Head of Ops at Acme",
    "contact_job_title": "Head of Operations",
    "contact_industry": "Software",
    "contact_seniority": "Head",
    "contact_location_state": "California",
    "contact_location_country": "United states",
    "company_name": "Acme",
    "company_domain": "acme.com",
    "company_industry": "Software",
    "company_keywords": ["social", "metaverse"],
    "company_employees_range_start": 11,
    "company_employees_range_end": 50,
    "company_linkedin_url": "https://www.linkedin.com/company/acme"
  }]
}
```

That row becomes:

- `profile_text`: `head of ops at acme software head of operations acme head software
  california united states`;
- `source_fields`: `{"contact_job_title": "Head of Operations", "company_keywords": "social,
  metaverse", "contact_location_state": "California", "contact_location_country": "United
  states", "contact_seniority": "Head"}`;
- a `Company` keyed `acme.com` with the band 11–50.

It matches title `head operations`, tag `social`, place `California, United States` and
seniority `head`.
