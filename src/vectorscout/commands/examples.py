"""Example combinations shown by `help examples` (PLAN.md §3.7).

Tests check that every line here parses and binds against the registry, so
help can never show an example that would not work.
"""

from __future__ import annotations

COMBINATORS: list[tuple[str, str, str]] = [
    (">", "Refine: each step works on the previous result; with [n] it targets that item", "scan > deep > [2]"),
    (
        "&&",
        "And then: run the next command only if the previous one succeeded",
        'learn "attention" && working "attention"',
    ),
    (";", "Then, regardless: run the next command even if the previous one failed", 'scan ; focus "quantization"'),
    ("[*]  [1-3]", "For each: run the command once per numbered item", 'jargon "RAG" > explain [*]'),
]

REFERENCES: list[tuple[str, str]] = [
    ("[2]  [1.2]", "A numbered concept in the most recent output"),
    ("[1-3]", "A range of numbered concepts"),
    ("[*]", "Every top-level numbered concept"),
    ("#4  #3-#7", "Session entries (for pin and doc)"),
    ("[S#]", "A citation in an answer, e.g. S1 (shown, never typed)"),
]

EXAMPLE_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "Learning a new concept",
        [
            ('teach "RAG"', "Full guided lesson: definition, foundations in order, then RAG itself"),
            ('foundation "RAG" > learn > [2]', "RAG's prerequisite map, then a beginner explanation of prerequisite 2"),
            ('foundation "RAG" > teach > [1.2]', "Teach one prerequisite from its own foundations up"),
            ('jargon "RAG" > explain [*]', "RAG's technical terms, each explained simply"),
            ('jargon "transformers" > deep [1-3]', "Deep explanations of the first three terms"),
            ('learn "attention" && working "attention"', "Beginner explanation, then step-by-step mechanics"),
            ('isolate "embeddings" > explain', "The core idea, then simplified with analogies"),
            ('deep "attention" > isolate > [2.1]', "Go deep, then focus on one sub-idea"),
        ],
    ),
    (
        "Keeping up",
        [
            ("scan", "Top 3–5 updates from all sources"),
            ("scan > deep > [2]", "Today's updates, then a technical deep dive on item 2"),
            ("scan > jargon > [1]", "The new terms needed to follow update 1"),
            ('focus "agents" > isolate > [1]', "Agent updates, then the core idea of the first"),
            ('scan ; focus "quantization"', "General updates, then quantization updates even if the scan fails"),
            ("scan week > expand > [1]", "This week's trends, then everything about the first"),
        ],
    ),
    (
        "Mapping a field",
        [
            ('core "computer vision" > teach > [1]', "The field's key concepts, then a lesson on the first"),
            ('archive "NLP" > deep > [3]', "How NLP evolved, then depth on the third milestone"),
            ('core "reinforcement learning" > jargon [*]', "The vocabulary of every key concept"),
            ('compare "LoRA" vs "QLoRA" > jargon', "The differences, then the terms both rely on"),
        ],
    ),
    (
        "Research and ideas",
        [
            ('search "quantization" && foundation "quantization"', "Collect papers, then show the prerequisite map"),
            ('whatif "RAG with a prerequisite graph" > expand > [2]', "Novelty check, then the closest related work"),
            ('expand "mixture of experts" > working', "Everything about MoE, then how it works"),
        ],
    ),
    (
        "Sessions and documents",
        [
            ("session new rag-week-1", "Start recording a named session"),
            ('teach "RAG" > doc "RAG course"', "The full lesson as a PDF with the concept map and sources"),
            ('learn "RAG" && jargon "RAG" && working "RAG" && doc "RAG notes"', "Three outputs in one PDF"),
            (
                'foundation "transformers" > learn [*] > doc "Transformer foundations"',
                "Every prerequisite explained, as a study guide",
            ),
            ('doc session "RAG study notes"', "The whole session as study notes, foundations first"),
            ('doc session journal "Week 1"', "The session as a dated learning journal"),
            ('doc pinned "RAG essentials"', "Only pinned entries and notes"),
            ('recall "attention" > doc "Everything I learned about attention"', "One concept across all sessions"),
        ],
    ),
]

# Shown by plain `help` (a short selection).
TOP_EXAMPLES: list[tuple[str, str]] = [
    ('teach "RAG"', "Learn RAG from its foundations up"),
    ('foundation "RAG" > learn > [2]', "Map, then explain prerequisite 2"),
    ('jargon "RAG" > explain [*]', "Every term, explained simply"),
    ("scan > deep > [2]", "Today's updates, then depth on item 2"),
    ('doc session "RAG study notes"', "Your session as study notes"),
]
