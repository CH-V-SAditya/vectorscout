# Evaluation answers, 2026-12-20

Saved model and research answers behind every Phase 5b figure in
PROGRESS.md and docs/CASE_STUDY_PREREQUISITES.md. With these files the
evaluations re-score without any API call or web search.

| File | What it holds | Produced by |
| --- | --- | --- |
| `proposals.json` | The model's proposed foundations and related concepts for 50 gold concepts (prompt v3, Gemini 3.6 Flash) | `test_live_proposals_raise_recall` |
| `proposals.research.json` | Research-graph answers for the same concepts: `B` with the Wikipedia intro, `C` with Tavily only (109 searches, 109 calls) | `test_live_research_setups` |
| `proposals.stage_b.json` | The Stage B verifier's type for 784 candidate pairs, `notes` and `blind` arms (54 calls) | `test_live_stage_b_verifier` |

Re-score:

    VECTORSCOUT_LIVE=1 VECTORSCOUT_EVAL_PROPOSALS=tests/eval/runs/2026-12-20/proposals.json \
        uv run --env-file .env pytest tests/eval -k "proposals or research_setups or stage_b" -s

The files hold concept IDs, short reasons written by the model and the URLs
of pages it cited; no page text and no keys.
