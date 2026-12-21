# VectorScout: project case study

**From foundations to frontier.**

VectorScout is a command-line Knowledge Navigation System for AI. Ask it
about a concept such as *transformer* and it can:

- show what to learn first, in learning order;
- teach the concept from its foundations up;
- keep you current with cited updates from papers and blogs;
- record your learning sessions so they can become documents.

This document covers three things:

1. why the project exists;
2. how it was planned before any code was written;
3. how it has been built, phase by phase.

It then follows one feature, the **prerequisite graph**, in depth. That
feature goes from a weak first version to a measured, high-precision
design, and it shows how decisions in this project are made: measure
first, and change the design only when the numbers say so.

Every number here comes from a test or an evaluation in the repository.
The model and search answers behind the evaluations are saved, so the
tables can be re-scored without new API calls.

---

## At a glance

| | |
| --- | --- |
| Status | Phases 0–10 done (foundations, storage, fetching, concept linking, feeds, prerequisite graph, map commands, concept commands, guided lessons, PDF documents, research commands) and Phase 11 part 1 (keys, cost report, offline behaviour, packaging); release candidate 1.0.0rc1 in manual testing; Phase 11 part 2 (quality evaluations) next; Phase 12, a command panel opened with F1, planned for 1.1 |
| Code | Python 3.12, about 17,200 lines of source and 9,700 lines of tests (all lines of the `.py` files) |
| Tests | 813 automated tests: unit, API (recorded responses), latency, citation and evaluation; live tests only on demand |
| AI | Gemini by default, Claude as an option, behind one provider-neutral client |
| Data | Wikidata, Wikipedia, arXiv, Semantic Scholar, Hugging Face, five blogs, Tavily web search |
| Storage | One local SQLite file: documents, full-text search, vectors (sqlite-vec), the concept graph, caches, the fetch queue |
| Headline result | Prerequisite links shown by default are 95 % correct (structure alone: 68 %) |

---

## 1. Why VectorScout exists

Learning a topic in AI is slow for two reasons:

- **Order:** nobody tells you what to understand first. A paper on
  transformers assumes attention, softmax and neural networks, and a
  learner finds the gaps one at a time.
- **Noise:** new papers and posts arrive daily. Keeping up means reading
  many sources to find the few that matter.

Chat assistants answer questions, but they don't keep a map of what you know,
don't show where an answer came from, and give a different answer each time.
VectorScout is built on four ideas instead:

1. **A map before answers:** concepts and their prerequisite links are
   stored as a graph, so "what do I need first?" has a stable,
   inspectable answer.
2. **Cited, not invented:** every fact shown points to a stored source. An
   AI answer with an uncited claim is not shown.
3. **Paths and sessions:** each study topic is its own workspace, and each
   stretch of work is recorded so it can be recalled or turned into a PDF.
4. **Cheap by design:** users bring their own API keys, so every AI call
   and web search is bounded, cached and never repeated.

**Example session** (the commands are planned; the first ones work today):

```text
vectorscout [transformers / week-1]> search "speculative decoding"
vectorscout [transformers / week-1]> foundation transformer
vectorscout [transformers / week-1]> foundation > [1.2]
vectorscout [transformers / week-1]> teach attention
vectorscout [transformers / week-1]> doc "Attention, from the ground up"
```

---

## 2. How it was planned

### 2.1 Plan first, code second

Before any code, the owner and Claude agreed a written plan (`PLAN.md`).
The plan is the **MVP**; anything later goes to `FUTURE_SCOPE.md`. Three
reference documents were written next, so every phase builds against the
same design:

- `docs/REPO_STRUCTURE.md`: where code goes, and the layering rules;
- `docs/API_FLOW.md`: how a typed line flows through the system;
- `docs/DATABASE.md`: the schema and migrations.

`PROGRESS.md` records each working session: what was built, test results,
live measurements, bugs found and decisions taken.
`VectorScout_Development_Challenges.md` records the hard problems as
problem statements, with the options considered and the decision.

**Roles:** the owner sets direction, makes the product decisions and
reviews; Claude (an AI coding assistant) writes the code and the
documents. One rule shaped the project: **discuss before changing the
plan**. When an evaluation suggested a different direction, the change was
proposed, discussed and recorded before it was built.

### 2.2 Decisions made up front

| Topic | Decision | Why |
| --- | --- | --- |
| Interface | One interactive shell with a small command language, not a chat | Outputs are structured and addressable (`[1.2]`), so commands can be chained: `foundation transformer > [2] && learn` |
| Orchestration | Fixed **workflows**, not open-ended agents | Each command has known steps, so its cost is known and it can be tested. One bounded exception, chosen later (§4.3) |
| Concept identity | Wikidata IDs (QIDs) | Every concept has a canonical, citable identity with aliases |
| Storage | SQLite with sqlite-vec and FTS5; graph algorithms in memory | One local file, one transaction for documents, vectors and the graph. No database server at this scale |
| AI | Hosted model behind one provider-neutral client; a small tier and a mid tier | Cost matched to the task; the provider is a config choice |
| Sources | Official APIs and feeds (RSS, Atom, WordPress, arXiv, Wikimedia); no HTML scraping | Respect each site's terms and rate limits |
| Citations | A citation contract for every phase | No fact without a stored source |

### 2.3 Rules that apply to every phase

- **Cost tiers:** every command is assigned a tier (free, one small call,
  one mid call, fetch and one call…) before it is built. Map commands such
  as `foundation` make no AI calls once a concept is built. Answers are
  cached by (command, concept) and shared across paths.
- **Citation contract:**
  - every paper has an arXiv ID or DOI;
  - every concept has a Wikidata or Wikipedia link, or is marked
    provisional with the documents it came from;
  - every graph link stores its evidence;
  - every AI sentence that states a fact cites a retrieved source.
- **Testing standard:** a phase is done only when four kinds of test
  pass:
  - **unit:** pure logic;
  - **API:** recorded responses, plus errors such as 304, 429, timeouts
    and robots.txt;
  - **latency:** each command against its time budget;
  - **citation:** the contract above.

  The normal test suite never touches the network.
- **Latency budgets:** for example, start-up under 1 s, `help` under
  100 ms, a cached `foundation` under 300 ms to the first frame, and a
  warm `search` under 1 s.
- **Politeness:** every external request goes through one rate-limited
  pipeline that follows each provider's published rules:
  - arXiv: one request per 3 seconds;
  - Wikimedia: 10 requests a minute without a contact, 200 with one;
  - every site: robots.txt and Cache-Control are respected.
- **Privacy:** API keys are never logged or printed. Nothing personal is
  sent unless the user sets a contact for Wikimedia's user agent.
- **Terms first:** a provider's terms of service are read before it is
  integrated.

### 2.4 Phases

The MVP is split into twelve phases. Each phase ends with its tests
passing and a commit.

| Phase | Scope |
| --- | --- |
| 0 | Shell, command syntax, help, rendering framework |
| 1 | Storage, paths and sessions |
| 2 | Fetch pipeline and `search` |
| 3 | Concept linking |
| 4 | Feeds, `source`, `scan`, `focus` |
| 5 | Prerequisite graph |
| 5b | AI-proposed links and web research (added after Phase 5's evaluation) |
| 6 | `foundation`, `core`, `jargon`: the map commands |
| 7 | Concept commands (`learn`, `explain`, `deep`, `compare`, `ask`…) |
| 8 | `teach`: a guided lesson from the foundations up |
| 9 | `doc`: PDF documents from sessions |
| 10 | Research commands (`expand`, `archive`, `whatif`, `scan week`) |
| 11 | Evaluation, hardening, the `key` command, packaging |
| 12 | After the MVP (1.1): a command panel on F1 with every command and the combinators |

Phase 5b was not in the original plan. Phase 5's evaluation showed that
structure alone found only one prerequisite in eight, so a new phase was
proposed, discussed and added (§5.2).

---

## 3. Architecture

```text
 typed line
     │
 syntax.py ──► executor ──► command ──► workflow ──► knowledge / storage / fetch / ai
 (parse,        (chains,     (binds      (fixed        (graph, retrieval,    (HTTP)  (models)
  addresses)     failsafe,    arguments)  steps)        SQLite)
                 recording)
     │
 rendering (Rich or plain text; Sources footer; citation check)
```

**Layering rules** (checked in review):

- only `storage/` runs SQL;
- only `fetch/` makes HTTP requests;
- only `ai/providers/` calls a model.

Commands never fetch, query or call a model directly; they call workflows.

**Main pieces:**

- **Shell and syntax:**
  - Rules: case-insensitive commands; addresses `[1.2]`, `[1-3]` and
    `[*]`; operators `>` (refine), `&&` and `;`.
  - Failsafe: if any part of a chain is unclear, only the first command
    runs.
  - Help: generated from one command registry, so it never goes out of
    date.
- **Workspace:** paths (one per study topic) and sessions (a recorded
  chain of commands) are separate entities that can be linked and merged.
  One recorder writes every command, so no command can skip recording.
- **Fetch pipeline:**
  - a registry of sources and a scheduler that picks only sources that are
    due;
  - a per-host rate limiter stored in SQLite, so limits hold across two
    shells and restarts;
  - conditional requests (ETag, Last-Modified), backoff with Retry-After,
    and one adapter per source type.
- **Knowledge layer:**
  - documents, chunks, full-text search and vectors, with hybrid retrieval
    (reciprocal rank fusion);
  - a concept dictionary of 555 concepts and about 4,000 aliases, built
    from Wikidata and Wikipedia;
  - the prerequisite graph.
- **AI client:**
  - structured output validated against a pydantic schema;
  - one retry that tells the model why its answer was rejected;
  - a sentence-level citation check;
  - prompt caching and a usage log;
  - Gemini and Claude backends return the same reply shape.

---

## 4. What has been built (Phases 0–10)

### 4.1 Phase by phase

| Phase | Built | Tests at the end | A measured result |
| --- | --- | --- | --- |
| 0 | Shell, parser, registry of all 27 commands, executor, help, renderer, plain-English patterns, usage log | 234 | Parsing a line about 0.04 ms; start-up to `help` under 1 s |
| 1 | SQLite with migrations and backup, paths, sessions, notes, pins, `recall`, path and session merge | — | Isolation between paths; merges restore exactly |
| 2 | Fetch pipeline, arXiv / Semantic Scholar / Hugging Face adapters, chunking, local embeddings, hybrid retrieval, AI client, `search` | 369 | Warm search about 5 ms; the rate limiter holds across two real processes |
| 3 | Concept linking: Aho-Corasick dictionary, disambiguation by embeddings, AI only for close calls, Wikidata lookups for unknown topics | 431 | Linking under 9 ms per document (124 mentions, no AI calls) |
| 4 | RSS / Atom / WordPress feeds, feed discovery, robots.txt (RFC 9309), stories and ranking, `scan`, `focus`, `source` | 482 | A live cold scan took 20 s over 9 sources (budget 30 s); a second scan sent no requests |
| 5 | Prerequisite graph from Wikidata, Wikipedia and RefD; noisy-OR scoring; learning order; concept importance | 521 | A cached graph read takes 2 ms |
| 5b | AI-proposed links, Tavily web research (LangGraph), confirmed view, usage display | 580 | Default view 95 % precise (§5) |
| 6 | `foundation` (numbered prerequisite tree, drill-down, `--all`), `core`, `jargon`; every node cites its source; no AI calls of their own | 599 | A built map renders in under 300 ms |
| 7 | `isolate`, `learn`, `explain`, `deep`, `working`, `compare`, `ask` from cited evidence only (Wikipedia introduction plus stored passages); shared answer cache; plain-English requests translated by one small call, checked, and proposed | 623 | A saved answer renders in about 2 ms; no evidence means no AI call |
| 8 | `teach` with `continue` / `skip` / `stop`: a course from the confirmed prerequisite graph, one cached lesson per step, each tied to the main concept; resumable per path | 648 | Our own time under 3 s to the first lesson and 2 s between lessons (model faked) |
| 9 | `doc`: PDFs (Typst) from a line, entries, pinned items, a session as study notes (foundations first) or a journal, or a whole path; concept maps and timelines; captioned images from cited sources; one bibliography | 682 | A whole course as study notes builds in about 1 s; no AI calls |
| 10 | `expand` (one explanation from every source), `archive` (dated milestones from older, widely cited work), `whatif` (related work and a cautious novelty status), `scan week` (the week's stories grouped into trends) | 726 | One mid call each; a repeat the same day sends no request and makes no call |
| 11 (part 1) | `key set/remove/status` in the OS keyring (never shown, logged or recorded; pasted keys refused); `vectorscout --usage` cost report; offline behaviour; packaging; an end-to-end session test | 813 | Start-up unchanged: keys are read in the background, not at launch |

### 4.2 Problems found along the way

Each problem below was found by a test, a measurement, a live run or a code
review, and the fix is in the code:

- **A code review of Phase 9** (Claude Code's `/code-review`) found six bugs
  the tests had missed, each now covered by a test:
  - study notes spanning sessions were ordered by entry number, which
    restarts in every session;
  - `teach X > doc [1-2]` made one identical PDF per item;
  - the 5 MB image cap was checked only after the whole body was in memory;
  - the six-second image budget did not cover robots.txt or the wait for a
    host's slot;
  - a knowledge-store failure stopped even a plain session document;
  - a tall concept map could print taller than the page.
- **A review of the key handling** (Phase 11, four independent reviewers,
  each finding checked by an adversarial verifier) confirmed 16 of 17
  findings before commit. The worst: a Semantic Scholar key typed next to
  punctuation (`learn x;<key>`) slipped past the "this looks like a key"
  check, was stored in the session and once reached the model. The check
  now looks at every run of characters, whatever surrounds it, and no
  longer refuses ordinary topics such as "task-oriented dialogue".
- **Tests tied to the calendar:** three tests passed only because of
  today's date (one began failing on 2026-12-21). They now pin their clocks.
- **Live runs of the research commands** (Phase 10, billed, each claim
  checked by hand against the stored sources):
  - Gemini wrote grouped citations such as `[S1, S5]`, which the check
    read as uncited, so a correct `expand` answer was refused twice. Such
    markers are now split into one per source before the check.
  - `scan week` put 34 of 40 stories into one "trend". On that week's
    stories, two unrelated stories already scored 0.73 on average, so a
    cut-off of 0.75 to a group's centre joined almost everything. A story
    must now score 0.80 with every story in its trend; the rerun gave five
    trends, each on one topic.
  - `whatif` sent a 15-word idea to arXiv as one exact phrase and found
    nothing, so its verdict rested on three web pages. One small model call
    now turns a long idea into two or three short searches, and the
    workflow may broaden its searches once, never more. The rerun found 36
    papers and changed the verdict from "possibly novel" to "exists
    partially", naming four systems that already order retrieval by
    dependencies.
  - Semantic Scholar's shared pool refused `archive`'s searches (429). It
    now makes no paid call with fewer than three dated sources and suggests
    a free API key.
- **A milestone nobody would choose:** `archive "natural language
  processing"` offered "SAS" (1976), reached through the concept
  hierarchy. Only key concepts that the stored sources mention are dated
  now.
- **Dead code:** a sweep (vulture, then each candidate checked by hand)
  removed about 30 unused functions, constants and fields, among them a
  table write nothing read (`concept_importance`). Helpers only tests used
  moved into the tests. The same sweep found that `fetch_log` was never
  pruned; it is now kept to 30 days as designed.

- **A withheld answer leaked:** the "summary not shown" message quoted the
  uncited sentence it had rejected. Errors no longer quote rejected text.
- **A slow import:** the Anthropic SDK took 3.5–4 s to import even without
  a key. It is now loaded only when used, which keeps start-up under 1 s.
- **Wikimedia rate limits:** Wikimedia answered 429 to rapid requests
  without a contact. Requests are now 6 s apart by default, as its policy
  asks.
- **Wrong redirects:** broad Wikipedia redirects mapped "Adam" (the
  optimiser) to SGD. The dictionary now checks which article a redirect
  lands on.
- **Clock drift in tests:**
  - Some time windows used SQLite's real clock, so tests drifted. They now
    use the workflow's clock.
  - The same issue later broke four feed tests on the day the real clock
    passed the tests' fixed fake time. The fixture now pins those times.
- **A model that changed its mind:** the small model answered the same
  batch differently on repeated runs. Prerequisite judgements moved to
  the mid tier, which gave three identical runs.
- **A source that over-ranked:** Hugging Face papers dominated the news
  ranking. Their weight was reduced, with at most two stories per source.
- **A model retired:** Gemini 2.5 was closed to new keys (404). The
  defaults moved to the Gemini 3.5 family through configuration alone.
- **An empty map without a key:** the app always builds an AI client, so
  "AI is off" was never detected and the map showed nothing. It now
  falls back to the links Wikidata and Wikipedia support.
- **A reveal that lost its line breaks:** the animated map printed as one
  line. A narrow-terminal test caught it.

### 4.3 Decisions made during the build

- **Gemini as the default provider** (between Phases 2 and 3): one
  provider-neutral client, with each backend in `ai/providers/`. Claude
  stays an option.
- **On-demand ingestion over bulk download:** `search` fetches only what a
  topic needs and stores it for reuse. Feed items are full-text indexed at
  once but embedded only when first used, because local embedding runs at
  about 20 chunks a second.
- **One bounded LangGraph graph** (Phase 5b, the owner's choice):
  - It covers concept web research only: search, the model proposes
    links, and if the results are weak, one narrower search.
  - Its nodes are the project's own functions, with no LangChain wrappers.
    Code, not the model, decides the route.
  - It is capped at 2 searches and 2 model calls per concept.
  - Tracing is forced off, and LangGraph loads only when research runs.
- **Tavily instead of Google:** Google's grounding terms forbid storing
  or indexing results, which is what a knowledge graph does (§5.3).
- **Search loops only where a live run asks for one:** the plan allowed a
  bounded loop for `whatif` and `expand`. Live runs showed `whatif` missing
  related work and `expand` finding enough, so only `whatif` got one: at
  most two small calls, with the stopping rule in code.
- **A usage display:** the shell's toolbar shows the day's model tokens
  and the month's Tavily searches. Both are counted locally, at no cost.

---

## 5. Deep dive: which concepts should a learner study first?

### 5.1 The problem

A prerequisite link says "understand A before B". A wrong link sends a
learner off to study something they don't need. A missing link leaves a
gap they don't know about. Both errors cost a learner time and trust, so
the feature has to be **measurably** right, not just plausible.

**Constraints:**

- **Cost:** every AI call and web search must be bounded, cached for good
  and never repeated.
- **Speed:** a concept seen before must load instantly; the cached read
  takes 3 ms.
- **Provenance:** every link must show its evidence: a Wikidata statement,
  a Wikipedia passage, the model's reason, or the web page it read.
- **Licensing:** data from search providers must be allowed to be stored
  in a knowledge graph.

**How it is measured:**

- **Gold set:** 50 AI concepts with 196 hand-labelled direct prerequisites
  (`tests/eval/gold/prerequisites.json`). Claude drafted it and the owner
  reviewed it. A second set lists related concepts (39 concepts, 222
  links). The owner's review of it kept every entry as related (§5.8).
- **Metrics:**
  - precision: how many of the links shown are right;
  - recall: how many real prerequisites are shown;
  - F1, which combines the two.

  All are scored over direct prerequisites.
- **Reproducibility:** all model and search answers are saved
  (`tests/eval/runs/2026-12-20/`), so every table below can be re-scored
  for free.
- **Known weakness:**
  - With 50 concepts, each figure has an uncertainty of roughly ±0.07.
  - Because Claude drafted the labels, they partly measure agreement with
    one model family. An independently labelled set is an open item.

### 5.2 Structure alone (Phase 5)

The first version used no AI at runtime:

- **Wikidata statements:** "subclass of", "part of", "based on", "uses".
- **Wikipedia links:** which articles a concept's introduction links to.
- **RefD:** a link-based measure from the research literature.
- **Dates:** which concept came first.

The signals were combined with a noisy-OR into accepted, pending or
rejected links.

| Approach | Precision | Recall |
| --- | --- | --- |
| Structure (accepted links) | 0.68 | 0.13 |

This was precise, but it found only one prerequisite in eight. Structure
can't see a link that no article states. For example, the transformer
article never introduces softmax as something to learn first.

**Tried and dropped:** an AI "check" that asks the model to judge each
uncertain structural guess. On concepts the model already knew, it lowered
precision from 0.70 to 0.43.

### 5.3 The model proposes links (Phase 5b)

A literature search found that a large language model asked directly is
competitive with trained prerequisite classifiers (arXiv 2402.14293). So
a mid-tier model (Gemini Flash) is asked once per run, for the concept and
up to five of its prerequisites. It lists each concept's foundations and
related concepts. The names it gives are resolved to dictionary concepts
with no network calls, and the result is combined with the structure.

| Approach | Precision | Recall | F1 |
| --- | --- | --- | --- |
| Structure + model proposals (prompt v3) | 0.71 | 0.54 | 0.61 |

Recall quadrupled. Prompt iterations moved recall from 0.42 to 0.54. The
worked example in the prompt deliberately uses U-Net, a concept outside
the gold set, so the prompt can't leak answers.

### 5.4 Web search: Google could not be used, Tavily could

The owner wanted web research, but Google's Gemini grounding was ruled
out by its terms:

- They forbid caching, analysing or learning from grounded results, and
  forbid building an index from them. Storing derived links in a knowledge
  graph is exactly that.
- They require a Search Suggestions widget, which a terminal can't show.
- Google Custom Search is closed to new customers.

Tavily's terms allow this use, so Tavily was chosen
(`VectorScout_Development_Challenges.md` §2.2).

Research runs as the bounded LangGraph graph described in §4.3:

1. Search.
2. The model proposes links, citing the search results.
3. If the results are weak, search once more with a narrower query.
4. Combine both rounds.

**Surprise:** simply adding the researched links made things worse.

| Setup | Precision | Recall | F1 |
| --- | --- | --- | --- |
| A. Structure + proposals | 0.71 | 0.54 | 0.61 |
| B. A + research with the Wikipedia intro | 0.60 | 0.62 | 0.61 |
| C. A + research, Tavily only | 0.59 | 0.62 | 0.60 |
| D. No Wikipedia at all | 0.61 | 0.61 | 0.61 |

The links research adds beyond the model's own answer are only **29 %**
correct. The owner's rule was to drop Wikipedia if Tavily gave higher
precision. It didn't, so Wikipedia stayed.

### 5.5 The insight: agreement between independent sources

Read another way, the same data showed something useful: a link is far
more often right when two independent sources name it.

| Link supported by | Links | Precision | Recall |
| --- | --- | --- | --- |
| The model alone | 134 | 0.76 | 0.52 |
| The model + structure | 71 | 0.90 | 0.33 |
| The model + Tavily research | 68 | 0.93 | 0.32 |
| The model + research (with the Wikipedia intro) | 67 | 0.96 | 0.33 |
| All three | 51 | 0.94 | 0.24 |
| The model with no other support | 46 | 0.50 | 0.12 |

**Decision (the owner's choice of the most precise rule):** a link is
*confirmed* when the model's own proposal and the research both name it.

- Only confirmed links are shown by default. The rest are kept and shown,
  marked *suggested*, on request (`--all`).
- Without a search key, structure is the second source.
- Requiring all three sources was rejected: it gave the same precision
  with a quarter fewer links.

**An alternative considered and not adopted: Jev** (TypeSafe AI), a
decision model with per-answer probabilities. It was rejected because:

- it publishes no calibration evidence;
- it needs a prepaid account;
- its terms are unclear for an app distributed to other users;
- it would be another model's opinion on the same question, while free
  agreement between sources already gave a measured signal.

**A bug the evaluation caught:**

- Scored through the real code, the view measured 0.92, not 0.96.
- The cause: the model's note "these two are related, not one before the
  other" was stored under the same evidence kind as its foundation
  answers, so it counted as agreement.
- Only foundation-strength notes count now. Re-measured through the
  store: **precision 0.95, recall 0.32**.

### 5.6 Where the missing links are: a false-negative audit

An outside review argued that recall was low because the pipeline
produced too few candidates. Before changing anything, every gold link was
put into a bucket by what the system does with it:

| Share of gold links | Bucket |
| --- | --- |
| 33 % | Confirmed (shown) |
| 31 % | Named as a foundation by only one source |
| 22 % | Named by no source |
| 7 % | Named as "related", not as a foundation |
| 6 % | Only the structure has it |
| 3 % | Two steps away (A → B → C) |

- **Aliases are not the problem:** names that failed to resolve were
  concepts missing from the dictionary, not spelling variants.
- **Candidates are not the limit:** some source names 78 % of the gold
  links. The acceptance rule is what cuts that to 33 %.

So the useful part of the review was its second stage: a verifier that
classifies each candidate link.

### 5.7 Experiment: a Stage B verifier

**Setup:**

- **Stage A (candidates):** every concept that any source links to a gold
  concept, ranked by support and capped at 20 per concept. That gives 784
  pairs, reaching 147 of the 196 gold links (75 %).
- **Stage B (verifier):** a mid-tier model classifies each pair, about 30
  pairs per call, as one of:
  - unrelated;
  - related peer;
  - direct foundation;
  - transitive foundation;
  - implementation of;
  - the reverse direction.
- **Two runs:**
  - *notes:* the verifier sees every source's stored reason, cited page
    and Wikidata/Wikipedia evidence, and must name the notes it used;
  - *blind:* it sees only names and descriptions, to separate what it
    knows from what it copies.
- **Cost:** 54 calls, no web searches.

**Result:**

| View | Links | Precision | Recall | F1 |
| --- | --- | --- | --- | --- |
| Confirmed view (shipped) | 66 | **0.95** | 0.32 | 0.48 |
| Verifier, with notes | 170 | 0.65 | 0.57 | 0.61 |
| Verifier, blind | 154 | 0.68 | 0.53 | 0.59 |
| Both verifier runs agree | 137 | 0.72 | 0.51 | 0.59 |
| Confirmed, or both verifier runs agree | 150 | 0.73 | 0.56 | 0.63 |

The verifier recovers recall, but only at about the precision of simply
showing everything (0.71 / 0.54). Seeing the evidence notes barely
helped: 0.65 with notes against 0.68 blind. A verifier from the same
model family is largely a second sample of the same judgement.

**Where it does help:**

| Slice | Links | Precision |
| --- | --- | --- |
| One AI source; verifier says direct | 51 | 0.69 |
| One AI source; verifier says not direct | 75 | 0.29 |
| No AI source; verifier says direct | 32 | 0.31 |
| Confirmed, but verifier says not direct | 13 | 0.77 |

- **Second opinion:** on links only one source names, the verifier
  separates likely links from unlikely ones.
- **No discovery:** it can't find good links that no AI named.
- **No veto:** it shouldn't overrule confirmed links; the ones it rejects
  are still 77 % right.

**Decision:**

- The default view stays as it is (0.95 / 0.32), per the owner's
  highest-precision rule.
- The verifier is recorded as an option for ordering the *suggested*
  links (`--all`), with "likely" (0.69) above "unlikely" (0.29).
- That would cost about one cached mid-tier call per concept.

**Lesson:**

- The outside review's diagnosis ("too few candidates") didn't fit. The
  audit showed that the acceptance rule, not candidate generation, was
  the limit.
- Its proposed fix, a second model as verifier, is a good idea in
  general. Measured on this task, though, it does not beat agreement
  between genuinely independent sources.

### 5.8 From "related" to typed relations

The same graph powers related concepts: what else a learner exploring a
concept should see. They are scored against a second answer key (39
concepts, 222 links). With structure and the model's proposals, related
links shown are 52 % right (P 0.52, R 0.43); structure alone gives P 0.25.

**The owner's review** found that "related" mixed true peers with other
kinds of link:

- **Peers:** LSTM and GRU.
- **Umbrella fields:** computer vision under CNN.
- **Background theory:** maximum likelihood estimation under KL
  divergence.
- **Dated products:** GPT-4 and ChatGPT under GPT.
- **Tasks:** object detection under CNN.
- **Problems:** the vanishing gradient problem under RNN.

The owner set a boundary for true related concepts: siblings or
alternatives, companions, and direct variants.

**First attempt: remove the rest.**

- Dropping 27 umbrella, background and product entries from the answer
  key made precision fall to 0.47: the model offers exactly these entries.
- More importantly, removing them throws away information a researcher
  wants: which products use a method, which tasks it solves, which field
  it belongs to.

**Second attempt: label every link with its kind.** This was planned as
nine kinds in three groups:

| Group | Kinds |
| --- | --- |
| Same level | sibling or alternative; companion; variant |
| Bigger picture | parent field; background theory |
| In the world | task or application; product or release; dataset or benchmark; problem or phenomenon |

On reflection, it was too big for the MVP:

- **Overlapping kinds:** companion or task? Variant or product (is Jamba
  a variant or a product)?
- **Too little data:** 39 concepts are too few to measure nine kinds.
- **More model bias:** with Claude drafting the kinds, the answer key would
  lean further toward one model family.
- **Delay:** it would hold up Phase 6's main command, `foundation`.

**Decision (the owner's):**

- Keep one *related* category and remove nothing.
- Typed relations move to future scope, with conditions for picking them
  up:
  - score three groups before nine kinds;
  - the owner labels a sample independently;
  - take product releases from Wikidata, which records dates.

**Lesson:**

- A reviewer's "this entry is wrong" sometimes means "this entry is a
  different kind of thing", so deleting it is the wrong fix.
- The right fix, typing the relations, has to be sized to the evidence
  available to measure it. A smaller scope that ships beats a richer
  design that can't yet be measured.

---

## 6. Engineering practices that held up

- **Measure before shipping:**
  - Every candidate design was scored on a gold set before it shipped.
  - Twice the "obvious" improvement (the AI check, adding web research)
    lowered precision, and both were caught before users saw them.
- **Bounded AI:**
  - Calls are batched: 6 concepts per proposal call, 20–30 pairs per
    check call, one call for a whole news shortlist.
  - Each run has hard caps.
  - Every answer is cached for good, with the template version in the
    cache key.
  - Answers are validated against a schema, with one retry.
- **Fixed workflows, not open-ended agents:** a command makes a known
  number of calls, so its cost tier holds and it can be tested step by
  step.
- **Provenance everywhere:**
  - Every link stores its evidence and source URL.
  - Answers that don't cite are dropped.
  - arXiv results link to abstract pages, never redistributed PDFs.
- **Respect for providers:**
  - published rate limits, stored so they hold across processes;
  - robots.txt and Cache-Control;
  - conditional requests;
  - backoff with Retry-After.
- **Privacy and terms:**
  - API keys are never logged or printed.
  - Terms of service were read before any provider was integrated, and
    Google grounding was rejected on them.
- **Tests that mean something:**
  - 813 automated tests, written to fail when the feature is broken;
  - recorded real responses for API tests;
  - a guard that fails any test that touches the network;
  - latency budgets;
  - live tests and evaluations only on demand, because they cost money.
- **Fast start-up:** heavy libraries (AI SDKs, LangGraph, the embedding
  model) load only when needed, so the shell starts in under 1 s.

---

## 7. What is next

| Phase | What it delivers |
| --- | --- |
| 11 (part 2) | Retrieval, linking, `scan` ranking and `teach` quality against simple baselines; the 1.0.0 release once the release candidate passes manual testing |

## 8. Limitations and open questions

- **One related category:** related links mix peers, fields, background
  theory, products and tasks. Typing them is future scope (§5.8).
- **Gold set bias:** both gold sets were drafted by Claude. An
  independently labelled set, including recent concepts the model does
  not know, is the most important next step for the evaluation.
- **Unknown concepts:** concepts without the model's own proposal can
  never be confirmed, so their links stay *suggested*.
- **User corrections:** a command to mark a link wrong or add a missing
  one, kept as final, is planned. It is the only signal that is not a
  model's opinion.
- **Recall:** two thirds of real prerequisites are hidden by default. A
  verifier recovers them only at 0.65–0.72 precision (§5.7). The remaining
  levers are:
  - user corrections;
  - an independent gold set to re-tune against;
  - asking for more detailed foundations, since 22 % of gold links are
    named by no source.
- **Sources:** Anthropic and The Batch publish no feed at the usual paths,
  so they are not followed in the MVP. Semantic Scholar's shared public
  pool often answers 429 without a free API key.
- **The first map is slow:** a concept's first map took 37–59 s live,
  against a 10 s budget. Gemini's mid tier takes 3–31 s a call, and a map
  needs several calls spread over runs; later reads take milliseconds.
  The planned fixes are:
  - shipping precomputed answers for the bundled concepts;
  - drawing the structural map at once and filling in the AI links
    afterwards.
- **Single user, local:** everything runs on one machine against one
  SQLite file. A web interface and multi-user hosting are future scope.
- **Idea, not yet tested (2026-12-21): related concepts from cosine
  similarity.** The owner suggested linking concepts whose generated
  outputs (`learn`, `working` and so on) are close as vectors. The
  owner's doubt, which the analysis shares, is that it would not work
  well on its own:
  - AI texts all sit close together, so related and unrelated pairs
    score alike and no cut-off separates them cleanly;
  - every output of one command shares a template, which pulls them
    together whatever the concept;
  - one number says "close", but not prerequisite, part or related, and
    has no direction;
  - generated text partly reflects the evidence the model was given,
    which already names the neighbours, so it is not independent;
  - it gives no source a user could check (§2.3, the citation rule);
  - only concepts already studied have outputs, and `--refresh` could
    move links.

  Where it may still help: as one ranking signal among the others (as
  Wikipedia link overlap was), computed on source text (Wikipedia
  introductions, abstracts) rather than generated text; to spot two names
  for the same concept; and for personal suggestions from a user's own
  sessions. A free test is ready when wanted: score the Phase 5b related
  answer key by the similarity of the concepts' Wikipedia introductions,
  with the local embedding model and no AI calls, against the current
  method. Deferred by the owner; to be looked at later.
