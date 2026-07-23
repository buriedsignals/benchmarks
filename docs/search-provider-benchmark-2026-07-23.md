# Search provider benchmark — 2026-07-23

## Decision

Do not advance Firecrawl Search to the Scoutpost Beat Scout benchmark as a
replacement for Exa. Drop it from the current replacement candidate list.

Firecrawl tied Exa on the eight established investigative and technical search
cases, but it underperformed Exa on the four added Beat-style locality cases.
Manual editorial review made the gap clearer than the aggregate score: Exa's
first five results were more task-specific and locally grounded in all four
Beat scenarios.

This conclusion applies to the 2026-07-22 Firecrawl Search relevance-model
upgrade. It does not claim that Firecrawl is universally worse at factual
question answering or page extraction.

## What changed in the benchmark

Firecrawl's July 22 release changed the content returned by the existing
`/v2/search` API: the provider now places query-relevant page excerpts in the
result description by default. The API shape did not change.

The previous adapter truncated every provider's snippet at 240 characters.
This run retains up to 1,200 characters so Firecrawl's new excerpts can affect
downstream evaluation. Exa uses its returned highlights (falling back to
result text), and SearXNG uses its result content.

The search score now combines:

- first-page coverage of an expected primary source;
- a separate top-five check for that primary source; and
- first-page coverage of a useful secondary source.

Four cases modeled on Scoutpost's Beat retrieval risks were added: Swedish
renewable-energy policy, Stockholm school budgets, London housing policy, and
sparse-locality civic retrieval for Pontresina.

## Results

All 36 provider/case calls completed successfully.

| Provider | All 12 | Original 8 | Beat-style 4 | Primary in top 5 | Primary on page 1 | Secondary on page 1 | Median latency | Date fields |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Exa | **70.0%** | 82.5% | **45.0%** | **9/12** | 10/12 | 4/12 | **414 ms** | **61/120** |
| Firecrawl | 66.7% | 82.5% | 35.0% | 8/12 | 10/12 | 4/12 | 996 ms | 0/120 |
| SearXNG | 66.7% | **85.0%** | 30.0% | 8/12 | 10/12 | 4/12 | 499 ms | 19/120 |

Observed run cost was $0.084 for Exa, 24 Firecrawl credits, and zero marginal
API cost for the local SearXNG instance.

## Beat-style editorial audit

The domain probes are deliberately narrow and cannot replace reading the
result lists. The top-five review found:

- **Stockholm school budget:** Exa returned Stockholm education-board budget
  documents in positions 1–4 and relevant reporting at position 5. Firecrawl
  returned one general City of Stockholm education page at position 2; the
  remaining top results were national, commercial, academic, or YouTube
  material rather than municipal budget decisions.
- **London housing policy:** Exa's top five were London City Hall and current
  UK government housing-policy sources. Firecrawl led with a Facebook post,
  included a 2010–2015 policy page, and returned generic academic/blog
  material; no expected London authority appeared on page one.
- **Swedish renewable energy:** Exa returned the national plan, IEA analysis,
  the Swedish grid operator's network plan, and policy reports. Firecrawl
  returned relevant but more generic or evergreen sources, with the official
  government policy page only at position 5.
- **Pontresina local government:** Exa returned the municipality, a municipal
  board report, and local reporting. Firecrawl mixed the municipality and one
  local notice with a neighboring municipality, Facebook, and a tourism page.

Firecrawl's longer excerpts are useful context, but they did not compensate
for weaker source selection and locality in this Beat-oriented sample.

## Reproduction

Run from the repository root with local credentials configured:

```bash
python3 -m benchmarkers.cli doctor --category search \
  --allow-network --allow-paid

SEARXNG_URL=http://127.0.0.1:8899 \
python3 -m benchmarkers.cli run \
  --category search \
  --tool exa_search \
  --tool firecrawl_search \
  --tool searxng_search \
  --allow-network \
  --allow-paid \
  --timeout 90
```

Run environment:

- Firecrawl CLI 1.9.8, discovery only, 10 results per query;
- Exa `/search`, `type=auto`, 10 results with compact text and highlights;
- SearXNG image
  `searxng/searxng@sha256:4ebe6ab0297397426fe7ca015caab8f5ed3b50784cf968bfbda7887ea6b16f6e`,
  default engines, 10 results.

Search results are live and can move. This is a bounded product gate, not a
claim of statistical superiority across all web-search tasks. Revisit only if
Firecrawl materially changes ranking/locality behavior or Scoutpost's
retrieval requirements change.
