# VectorScout --- Development Challenges, Design Decisions, and Open Problems

> **Scope note:** This document consolidates the VectorScout-related
> challenges and ideas recoverable from prior discussions. It
> distinguishes problems the user explicitly reported from architectural
> trade-offs and research concerns. It does not present unverified
> implementation details as facts.

## 1. Core objective and project identity

VectorScout is the user's flagship AI-research and AI-engineering
project. Its intended purpose is to help a person explore research
papers and technical topics by turning retrieved information into a
structured, connected body of knowledge.

The central knowledge workflow is:

1.  Extract knowledge from sources.
2.  Represent that knowledge as concepts and facts.
3.  Identify relationships and prerequisite/dependency links.
4.  Retrieve relevant knowledge.
5.  Use the retrieved knowledge for grounded RAG responses.

The project is not intended to be merely a chatbot over PDFs. Its deeper
focus is knowledge representation, concept-dependency extraction,
knowledge graphs, retrieval quality, and the ability to explain what a
paper says while making its prerequisite concepts understandable.

## 2. Challenges explicitly encountered

### 2.1 RAG speed versus upfront ingestion

**Explicit design trade-off:** The user wanted RAG to be fast and
preferred an on-demand approach:

-   Search online for information relevant to the current question.
-   Fetch only the relevant material.
-   Chunk and process that material when needed.
-   Store the resulting knowledge in the vector database.
-   Avoid downloading and chunking a large body of data upfront.

This differs from a conventional bulk-ingestion-first workflow.

**Trade-off identified:** On-demand retrieval and ingestion can reduce
unnecessary upfront processing and avoid indexing large amounts of
irrelevant material, but fetching, chunking, embedding, and storing
information during a query may add latency to that query.

The design must balance: - Fast initial access to information. -
Avoiding unnecessary bulk ingestion. - Reusing previously fetched and
processed knowledge. - Query-time latency. - The value of building a
persistent knowledge base over time.

This was raised as a design concern; it should not be described as a
measured performance failure unless benchmarks establish that.

### 2.2 Web search for concept links: Google Search could not be used

**Encountered in Phase 5b (2026-12-20).** Concept links from structure
(Wikidata, Wikipedia) and from the model's own knowledge reached precision
0.71 and recall 0.54 on the prerequisite gold set. The user wanted web
search to find more: the model reads what pages say about a concept and
proposes its foundations and related concepts, with the pages as sources.

**The obstacle:** Gemini's Grounding with Google Search, the natural choice
on the default provider, cannot be used for this. Its terms
(aistudio.google.com/docs/terms):

-   Grounded results may be shown only together with Google's Search
    Suggestions (an HTML widget) to the end user who asked; a terminal cannot
    render it.
-   More decisively, grounded results may not be cached, stored (beyond chat
    history or display tuning), analysed or learned from, and their links
    may not be used to build an index or database. VectorScout stores every
    derived link permanently in its knowledge graph, so no interface change
    would make this compliant.
-   Google's other route, the Custom Search JSON API, is closed to new
    customers and ends on 1 January 2027.

Other providers were checked: Brave Search grants storage rights only on a
custom plan; Claude's web search has no stated storage restriction but no
free tier; Exa's terms could not be read.

**Also measured:** giving the model a concept's full Wikipedia article made
its links worse (prerequisite F1 0.49 against 0.61 without it), so "more
retrieved text" does not by itself raise the metrics.

**Solution: Tavily.** Tavily's Search API is built for feeding results to
models; its terms place no restriction on storing Output or using it to
build a database (only: no models competing with Tavily, no harmful or
high-risk use, internal business use with integration in the customer's
own applications). It has 1,000 free credits a month (1 per basic search),
and each user brings their own key. VectorScout sends one search per
concept, gives the results to the model as numbered evidence, and stores the
resulting links with the cited page as the source.

### 2.3 Knowing which AI-proposed prerequisite links to trust

**Encountered in Phase 5b (2026-12-20). Status: decided and built
(confirmed view, 2026-12-20); user corrections still to come.**

**Problem statement.** VectorScout shows a learner which concepts to study
before others. Many of these links are proposed by an AI model. A single
model answer cannot tell a learner whether a given link is reliable, and a
wrong prerequisite misleads them: they study something unnecessary, or skip
something they need. The problem is to give every shown link a trust level
that is cheap, honest and measurably right, without hiding useful links.

**Why it matters.** On the hand-labelled gold set (50 concepts, about 200
links), the shipped graph is 71 % precise with 54 % recall. About 3 in 10
links shown are wrong and about half the real ones are missing. That is in
line with published research, but too unreliable to present as plain fact.

**Constraints.**

-   Cost: no extra paid call per link shown; answers are cached for good.
-   Honesty: a trust level must be backed by a measured precision, not a
    vendor's claim or a model's self-reported confidence.
-   Coverage: links that cannot be confirmed should stay visible, marked
    as unconfirmed, rather than be dropped (recall matters for learning).
-   Licensing: any new provider must allow storing its answers and
    distributing the app to users who bring their own keys.

**What was measured** (saved answers, no new calls):

| Link supported by | Links | Precision | Recall |
| --- | --- | --- | --- |
| The model alone | 134 | 0.76 | 0.52 |
| The model and a structural guess (Wikidata or Wikipedia) | 71 | 0.90 | 0.33 |
| The model and Tavily research | 68 | 0.93 | 0.32 |
| The model and either of the two | 88 | 0.90 | 0.40 |
| The model with no other support | 46 | 0.50 | 0.12 |

Independent sources agreeing is a strong, free signal: links backed by a
second source are about 90 % precise, while the model's unsupported links
are right only half the time.

**Options considered.**

-   *A second AI check on each link* (Gemini, "A first / B first /
    neither"): tried in Phase 5; it lowered precision from 0.70 to 0.43 on
    proposed concepts, so it is not used for them.
-   *Jev (TypeSafe AI), a decision model with per-answer probabilities*:
    cheap and the right shape. But it publishes no calibration or accuracy
    evidence, needs a prepaid account, and its terms are unclear for an app
    distributed to other users. It would be another model's opinion on the
    same question. Not adopted; worth testing only on the unsupported slice
    if that slice proves too noisy.
-   *Searching the web for every concept*: raises confirmed coverage (71 to
    88 links at the same precision) at one Tavily search per concept, once.
-   *Dropping unsupported links*: raises precision but loses recall a
    learner needs. Rejected.

**Proposed resolution.**

1.  *Confirmed / suggested:* a link backed by the model and a second,
    independent source is shown as confirmed (measured about 90 %). Any
    other link is shown as suggested, with the model's reason.
2.  *Optional web confirmation:* with a Tavily key, one search per concept
    (once) confirms more links.
3.  *User corrections:* the learner can mark a link wrong or add a missing
    one; corrections are final and never overruled by a later answer. This
    is the only signal that is not a model's opinion.

**Decision (2026-12-20).** The user chose the most precise rule: a link is
confirmed when the model and Tavily research both name it, and only
confirmed links are shown by default; the rest stay available on request.
Jev is not used. Measured through the built store: precision 0.95, recall
0.32. The cost is recall: two thirds of real prerequisites are not shown by
default. A false-negative audit found the largest causes are links only one
source names (31 %) and links no source names (22 %), not alias or
resolution failures.

**Experiment: a second-stage verifier (2026-12-20).** An outside review
suggested separating high-recall candidate generation from a verifier that
types each candidate.

- **Audit first:** a false-negative audit showed candidates were not the
  limit. Some source names 78 % of gold links; the acceptance rule shows
  33 %.
- **Setup:** a mid-tier verifier typed 784 candidate pairs (54 calls), with
  and without the sources' notes.
- **Result:** it reached precision 0.65–0.72 at recall 0.51–0.57, about the
  same as showing every link (0.71 / 0.54), and seeing the notes did not
  help.
- **Where it helps:** on links only one source names, it separates
  0.69-precise links from 0.29-precise ones.
- **Decision:** not adopted for the default view. Kept as an option to
  order the suggested links.

**Open items.** The gold set was drafted by Claude and reviewed by the user,
so it partly measures agreement with Claude. An independently labelled set,
including recent concepts the model does not know, is needed before the
precision figures above are relied on.

### 2.4 "Related" is too vague: what kind of relation is it?

**Problem statement.** VectorScout shows each concept's related concepts
(for `jargon`, and later `compare` and `teach`). Today a related link is
one undifferentiated kind of link. On review, the user found the related
lists mixed very different things:

- **Umbrella fields:** computer vision under CNN; generative AI under GAN.
- **Background theory:** maximum likelihood estimation under KL
  divergence.
- **Dated product releases:** GPT-4 and ChatGPT under GPT; Stable
  Diffusion under diffusion models.
- **Tasks:** object detection under CNN.
- **Problems:** the vanishing gradient problem under RNN.

These sit next to true peers such as LSTM and GRU. A learner can't tell
an alternative to study instead from a field the concept belongs to, or a
product built on it.

**What was measured** (on the related-concepts answer key, from saved
answers, no API calls):

- With the draft key, related links shown are 52 % right (P 0.52, R 0.43).
- With the user's stricter key, which drops 27 umbrella, background and
  product entries, precision falls to 0.47 (R 0.45).
- So the model offers exactly these kinds of entries, and calling them
  plainly "related" or "wrong" loses information either way.

**Options considered:**

1. **Remove everything that isn't a sibling, companion or variant.** This
   gives a cleaner answer key, but it throws away links a researcher
   finds useful (which products use it, which tasks it solves). It was
   tried and reverted.
2. **Label every related link with one of nine kinds,** in three groups:
   - **same level:** sibling or alternative, companion, variant;
   - **bigger picture:** parent field, background theory;
   - **in the world:** task or application, product or release, dataset
     or benchmark, problem or phenomenon.

   This was planned, then deferred:
   - The kinds overlap (companion or task, variant or product: is Jamba a
     variant or a product?).
   - 39 concepts are too few to measure nine kinds.
   - Claude drafting the kinds would make the answer key lean further
     toward one model family.
   - It would delay Phase 6's main command, `foundation`.
3. **Keep one *related* category (chosen for the MVP).**

**Decision (the user's):**

- All related links stay in one *related* category, and nothing is
  removed.
- The answer key keeps every entry.
- Typed related concepts move to `FUTURE_SCOPE.md`, with the conditions
  for picking them up:
  - score three groups before nine kinds;
  - the user labels a sample independently;
  - take products from Wikidata.

**Open items:** related precision stays at 0.52. Some "wrong" links are
really a different kind of relation, which the single category cannot
express.

## 3. Architectural and knowledge-representation challenges

### 3.1 Moving beyond ordinary vector search

VectorScout's goal is broader than storing text chunks as embeddings and
returning similar passages.

The project is concerned with extracting concepts and facts from
information, representing them explicitly, and connecting them through
relationships and dependencies.

This creates several design questions: - What should count as a concept,
fact, or entity? - How should a concept be represented independently of
the source passage in which it appears? - How should relationships
between concepts be represented? - How should prerequisite relationships
differ from general semantic relationships? - How can retrieved passages
be connected to the concepts they support? - How can the system avoid
losing meaning when source documents are split into chunks?

### 3.2 Combining vector retrieval with structured knowledge

The architecture discussed included multiple complementary stores or
representations: - A vector index for semantic retrieval of source
chunks. - A metadata store for source and chunk information. - A
knowledge graph for concepts and their relationships.

The key challenge is deciding which information belongs in which
representation and keeping them consistent.

A vector database is useful for finding semantically relevant passages,
but similarity alone does not explicitly express that one concept is a
prerequisite for another. A graph can represent relationships and
dependencies, but it does not replace the need to retrieve the original
supporting evidence.

The system therefore needs to connect: - Original sources. - Source
chunks. - Extracted concepts and facts. - Relationships between
concepts. - Retrieval results. - Explanations generated from the
retrieved evidence.

### 3.3 Preserving provenance and source grounding

The proposed architecture emphasized provenance and keeping source
chunks separate from shared concept nodes.

This raises an important requirement: a concept should not become
detached from the material that supports it.

The system should be able to trace an extracted fact or concept back
to: - The source document or webpage. - The relevant chunk or passage. -
The context in which it was extracted.

This matters when multiple sources describe the same concept, when
sources disagree, or when a generated explanation needs to be checked
against the original material.

### 3.4 Extracting relationships and dependencies reliably

A major research and engineering concern is not merely extracting
isolated concepts, but identifying how they relate.

Examples of relationship types include: - A concept is a prerequisite
for another concept. - One concept is a component or specialization of
another. - A paper uses or extends a method. - A fact supports,
qualifies, or contradicts another fact.

The system needs to avoid treating every semantic association as a
prerequisite. Incorrect dependency links could produce misleading
learning paths and explanations.

### 3.5 Explaining papers and identifying prerequisites

One of VectorScout's intended capabilities is to help explain research
papers while identifying the concepts a reader needs to understand
first.

This implies several connected tasks: - Identify important concepts in a
paper. - Explain those concepts in accessible language. - Determine
which concepts are prerequisites. - Identify missing knowledge that
blocks understanding. - Organize prerequisite concepts into a useful
learning sequence. - Keep explanations grounded in retrieved source
material.

A paper summary alone would not satisfy this goal. The system must help
explain the conceptual structure behind the paper.

## 4. Agent architecture and coordination

The project concept included a set of specialized agents:

-   **Research Scout** --- discovers relevant research and source
    material.
-   **Paper Analyst** --- analyzes papers and extracts useful
    information.
-   **Knowledge Mapper** --- represents concepts and maps their
    relationships.
-   **Learning-Path Planner** --- organizes prerequisite concepts into a
    learning sequence.
-   **Fact Checker** --- checks claims and explanations against
    evidence.

The challenge is making these agents cooperate without creating
unnecessary complexity.

Questions that the architecture must resolve include: - Which agent owns
each responsibility? - What structured output does each agent produce? -
How does one agent pass results to another? - Which tasks can run
concurrently? - Which operations need controlled, sequential writes? -
How are errors, missing evidence, and conflicting results handled? - How
can the system avoid agents repeating the same retrieval or analysis
work?

A prior architectural direction used a deterministic command router,
specialized command agents, and a shared Knowledge API. The shared API
was intended to keep storage and retrieval logic centralized rather than
allowing every agent to manipulate databases independently.

## 5. Shared knowledge layer and system boundaries

The proposed architecture separated orchestration from knowledge
storage:

1.  A deterministic command router receives the user's intent.
2.  The appropriate command agent performs the task.
3.  Agents use a shared Knowledge API.
4.  The Knowledge API interacts with the vector index, metadata store,
    and knowledge graph.

This creates a useful boundary, but also introduces implementation
questions: - What operations should the Knowledge API expose? - How
should data schemas be defined? - How should the vector index, metadata,
and graph remain synchronized? - How should reads and writes be
coordinated? - How can the system keep agent logic independent of
storage implementation details?

The architectural direction also considered concurrent reads and
controlled writes. This is important because multiple agents may need to
inspect shared knowledge, while simultaneous updates can create
consistency problems.

## 6. MCP and tool integration

MCP tools were part of the intended technical scope.

The challenge is to make external capabilities available to agents
through well-defined tools without allowing tool integration to become
tangled with the core reasoning and knowledge logic.

The implementation needs clear boundaries between: - Agent decisions. -
Tool selection and invocation. - Data returned by tools. - Knowledge
extraction and storage. - Final user-facing explanations.

## 7. Token efficiency and orchestration complexity

Token efficiency was an explicit project concern.

A multi-agent system can consume unnecessary tokens when agents: -
Repeat the same research. - Pass entire documents when only a small
structured result is needed. - Re-explain context already available to
another agent. - Use long, unstructured handoffs. - Invoke agents for
tasks that deterministic code could perform.

The architecture therefore needs to consider concise structured outputs,
reuse of retrieved knowledge, and clear agent responsibilities.

A related architectural direction was a System-2-style
planner--executor--critic workflow. This raises a trade-off: additional
planning and critique may improve reliability, but extra reasoning
stages can increase latency, orchestration complexity, and token
consumption.

The goal is not to add agents or reasoning stages for their own sake.
Each stage should provide measurable value.

## 8. Retrieval quality and evaluation

The user's research interests for VectorScout explicitly include
retrieval quality, hypotheses, experiments, baselines, and evaluation
methodology.

This means the project should not rely only on examples that appear to
work.

Important evaluation questions include: - Does retrieval return the
passages actually needed to answer a question? - Does the system
retrieve prerequisite concepts, not just text that is lexically or
semantically similar? - Are extracted concepts and relationships
accurate? - Are explanations supported by their cited sources? - Does
the learning path put prerequisites in a sensible order? - Does the
multi-agent architecture outperform a simpler baseline? - Does the
system's extra complexity improve results enough to justify its cost?

A meaningful research contribution requires comparison against relevant
baselines and evidence from experiments. Architectural novelty by itself
is not evidence of improved performance.

## 9. Research directions and technical areas considered

The broader VectorScout work has touched or planned for the following
areas:

-   Retrieval-Augmented Generation (RAG).
-   Vector databases, including ChromaDB.
-   LangChain and LangGraph.
-   Knowledge extraction and structured concept/fact representation.
-   Knowledge graphs and dependency extraction.
-   MCP tools.
-   Planner--executor--critic and System-2-style orchestration.
-   Model distillation.
-   Quantization.
-   GGUF model formats.

These are related areas of exploration, not all confirmed implemented
components.

A continuing challenge is deciding which technologies solve a concrete
VectorScout problem and which would merely add complexity. The project
should not adopt a framework, database, model format, or agent pattern
without understanding its role in the architecture.

## 10. Scope and implementation sequencing

The earlier architectural discussion proposed building the system
incrementally, with a progression along these lines:

1.  A minimal `/search` capability.
2.  Source ingestion and storage.
3.  Paper or source explanation.
4.  Concept extraction.
5.  Relationship and prerequisite mapping.
6.  Learning-path generation.

The central challenge is controlling scope. Building all agents, graph
logic, ingestion, retrieval, and learning-path generation at once would
make it difficult to identify which part is failing.

A small working vertical slice is more useful than a large architecture
that cannot yet be tested or explained.

## 11. Consolidated challenge register

  ---------------------------------------------------------------------------
  Area                    Challenge or concern        Status
  ----------------------- --------------------------- -----------------------
  Web search for concept  Gemini grounding terms      Solved: Tavily Search
  links                   forbid storing or learning  API (Phase 5b)
                          from results; Google Custom 
                          Search closed.              

  Trust in AI-proposed    One model answer cannot     Built: confirmed =
  prerequisite links      show which links are        model + Tavily agree
                          reliable; 71 % precise      (P 0.95, R 0.32);
                          overall, 50 % unsupported.  others on request;
                                                      verifier tested, not
                                                      adopted (P 0.72)

  First map of a concept  37–59 s live against a      Open: ship answers for
  is slow                 10 s budget; Gemini's mid   bundled concepts, or
                          tier takes 3–31 s a call    draw structure first
                          and a map needs several.    and fill in AI links

  Kinds of related        "Related" mixes peers,      Deferred: one related
  concepts                fields, background theory,  category in the MVP;
                          products, tasks and         nine kinds moved to
                          problems; a learner cannot  future scope
                          tell them apart.            

  RAG ingestion           Prefer fetching and         Explicit design
                          processing relevant         preference
                          information on demand       
                          rather than bulk-ingesting  
                          everything.                 

  Query latency           On-demand fetching,         Explicitly recognized
                          chunking, and embedding may trade-off
                          increase query-time         
                          latency.                    

  Knowledge               Go beyond embeddings to     Core design goal
  representation          explicit concepts, facts,   
                          and relationships.          

  Data architecture       Coordinate vector index,    Architectural challenge
                          metadata store, and         
                          knowledge graph.            

  Provenance              Preserve links from         Architectural
                          extracted knowledge to its  requirement
                          original source chunks.     

  Dependency extraction   Identify genuine            Research/engineering
                          prerequisites rather than   challenge
                          generic semantic            
                          similarity.                 

  Paper understanding     Explain papers and surface  Core product goal
                          the concepts required to    
                          understand them.            

  Agent coordination      Define responsibilities,    Architectural challenge
                          handoffs, concurrency, and  
                          controlled writes.          

  Shared API              Keep storage and retrieval  Proposed architectural
                          behind a common Knowledge   direction
                          API.                        

  MCP integration         Expose tools cleanly        Planned technical
                          without coupling tools to   challenge
                          agent reasoning and         
                          storage.                    

  Token efficiency        Avoid repeated retrieval,   Explicit design concern
                          oversized handoffs, and     
                          unnecessary agent calls.    

  System-2 orchestration  Balance                     Design trade-off
                          planner--executor--critic   
                          reliability against added   
                          cost and complexity.        

  Evaluation              Measure retrieval,          Research requirement
                          extraction, grounding, and  
                          learning-path quality.      

  Baselines               Demonstrate improvement     Explicit research
                          against simpler             concern
                          alternatives.               

  Technology selection    Avoid adopting frameworks   Ongoing design
                          and model techniques        principle
                          without a clear purpose.    

  Scope                   Implement and validate the  Implementation strategy
                          system in small stages.     
  ---------------------------------------------------------------------------

## 12. What is known versus what still needs verification

### Explicitly stated by the user

-   The preference for fast, on-demand RAG ingestion over downloading
    and processing everything upfront.
-   Awareness that query-time processing may introduce latency.
-   Interest in knowledge extraction, concepts/facts, relationships,
    dependencies, knowledge graphs, and retrieval quality.
-   Interest in hypotheses, experiments, baselines, and rigorous
    evaluation.
-   The use of VectorScout as the flagship AI-research project.

### Architectural directions discussed

-   Specialized agents for research, paper analysis, knowledge mapping,
    learning paths, and fact checking.
-   A deterministic router and shared Knowledge API.
-   A vector index, metadata store, and knowledge graph.
-   Provenance-aware source chunks and shared concept nodes.
-   Concurrent reads and controlled writes.
-   Incremental delivery beginning with search and expanding toward
    ingestion, explanation, concepts, relationships, prerequisites, and
    learning paths.

### Areas not established as completed or measured

-   Production-ready agent orchestration.
-   A functioning knowledge graph with validated dependency extraction.
-   Benchmarked retrieval latency or retrieval accuracy.
-   Measured token savings from agent coordination.
-   Proven improvements over baseline RAG systems.
-   Completed distillation, quantization, or GGUF integration.

These should remain open implementation or research items until
supported by code, experiments, or measurements.

------------------------------------------------------------------------

**Guiding principle:** VectorScout's technical value should come from better
knowledge representation, retrieval, dependency understanding, and
verifiable explanations, demonstrated through measurable experiments.
