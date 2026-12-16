# Data sources: what the code needs from a provider

OpenOutFind uses an outside data source for two different jobs:

| Job | Provider today | How tightly the code is bound to it |
|:----|:---------------|:------------------------------------|
| **Discovery**: find people who match the ICP | BetterContact **Lead Finder** (free) | Tightly. `openoutfind/discovery.py` and the walk are written against Lead Finder's field names and how it matches text. There is no interface to swap it behind. |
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

### What each result row must carry

| Purpose | Fields |
|:--------|:-------|
| **Identity** | `contact_linkedin_profile_url`. This is the key for everything: dedupe in the store, the hub cache, `--exclude`, `--labels` and the email finder. A row without it is dropped |
| **The text the qualifier reads and embeds** (`TEXT_FIELDS`) | `contact_headline`, `contact_industry`, `contact_job_title`, `company_name`, `contact_seniority`, `company_industry`, `contact_location_state`, `contact_location_country` |
| **Matching searches locally** (`SOURCE_FIELDS`, kept on `Lead.source_fields`) | `contact_job_title`, `company_keywords`, `contact_location_state`, `contact_location_country`, `contact_seniority` |
| **The person** (`PERSON_FIELDS`) | `contact_full_name`, `contact_job_title` |
| **The employer** (`COMPANY_FIELDS`, `COMPANY_SIZE_FIELDS`) | `company_name`, `company_domain`, `company_employees_range_start`, `company_employees_range_end` |
| **The company record shared with the hub** (`COMPANY_RECORD_FIELDS`) | `company_linkedin_url` (the key), `company_description`, `company_head_quarters_city`, `company_head_quarters_country`, plus the employer fields above |

`contact_headline` matters most. It is the one field that really differs from person to person,
so it carries most of the signal the qualifier and the GP rank on, and a row without one is
dropped (`is_live_profile`). The other text fields are short categories.

Changing `TEXT_FIELDS` moves the embedding space, so every stored lead must be re-embedded.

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

## 4. Swapping a source

- **Only the email finder:** write one module that takes a LinkedIn URL and returns an email, a
  verification status and, ideally, first and last name, and wire it in as above.
- **Discovery:** the cheapest route is an adapter that answers `discovery.search` in Lead
  Finder's shape: it takes the four filters and the headcount band, returns rows under the field
  names above, pages by `limit`/`offset`, and reports a total count. Then the walk, the
  qualifier and the export run unchanged. Without a total count, or without the four filter
  types, the search model in `walk.py`, `compose.py` and `belief.py` needs reworking, not just
  the client.
