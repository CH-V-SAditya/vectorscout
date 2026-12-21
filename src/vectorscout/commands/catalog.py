"""Every VectorScout command: metadata for help, completion and validation.

Specs follow PLAN.md §3.4. Handlers are attached in `build_registry()` as
phases deliver them; a spec without a handler is reported as planned.
"""

from __future__ import annotations

from vectorscout.commands.registry import ArgKind, CommandSpec, Cost, Registry

BASICS = "Basics"
WORKSPACE = "Paths"
SESSIONS = "Sessions"
DISCOVERY = "Discovery"
MAP = "Map"
CONCEPT = "Concepts"
TEACHING = "Teaching"
RESEARCH = "Research"
OUTPUT = "Output"

GROUP_ORDER = [BASICS, WORKSPACE, SESSIONS, DISCOVERY, MAP, CONCEPT, TEACHING, RESEARCH, OUTPUT]


def _specs() -> list[CommandSpec]:
    return [
        # --- Basics ---------------------------------------------------------
        CommandSpec(
            name="help",
            group=BASICS,
            summary="List commands, combinators and examples, or explain one command",
            syntax="help [command | combinators | examples]",
            accepts="an optional command name or topic",
            cost=Cost.FREE,
            phase=0,
            arg=ArgKind.OPTIONAL_TEXT,
            aliases=("?",),
            examples=[
                ("help", "Every command, the combinators and the most useful combinations"),
                ("help teach", "Purpose, syntax, cost and examples for one command"),
                ("help examples", "All example combinations"),
            ],
        ),
        CommandSpec(
            name="exit",
            group=BASICS,
            summary="Leave VectorScout (your session is saved)",
            syntax="exit",
            accepts="nothing",
            cost=Cost.FREE,
            phase=0,
            arg=ArgKind.NONE,
            aliases=("quit",),
            examples=[("exit", "Leave the shell")],
        ),
        CommandSpec(
            name="key",
            group=BASICS,
            summary="Set, remove or check your API keys (model, web search, papers), kept in the OS keyring",
            syntax="key set <name> | key remove <name> | key status",
            accepts="an action and a key name: gemini, claude, tavily or semantic_scholar",
            cost=Cost.FREE,
            phase=11,
            arg=ArgKind.SUBCOMMAND,
            subcommand_required=False,
            subcommands={
                "set": "key set <name>",
                "remove": "key remove <name>",
                "status": "key status",
            },
            examples=[
                ("key set gemini", "Asks for the key without showing it and stores it in the OS keyring"),
                ("key status", "Which keys are set (never the keys); web search is off without a Tavily key"),
                ("key remove tavily", "Deletes the stored key after asking"),
            ],
        ),
        # --- Paths ----------------------------------------------------------
        CommandSpec(
            name="path",
            group=WORKSPACE,
            summary="Create, list, merge or restore research paths",
            syntax="path create <name> | path list [all] | path merge <a> <b> as <name> | path restore <name>",
            accepts="an action and a path name",
            cost=Cost.FREE,
            phase=1,
            arg=ArgKind.SUBCOMMAND,
            subcommands={
                "create": "path create <name>",
                "list": "path list [all]",
                "merge": "path merge <a> <b> as <name>",
                "restore": "path restore <name>",
            },
            examples=[
                ("path create quantization", "A new, empty path for studying quantization"),
                ("path list", "All active paths, the current one marked"),
                ("path merge lora qlora as finetuning", "Combine two paths into one; the originals are archived"),
            ],
        ),
        CommandSpec(
            name="switch",
            group=WORKSPACE,
            summary="Switch to another path (shows a picker without a name)",
            syntax="switch [path-name]",
            accepts="an optional path name",
            cost=Cost.FREE,
            phase=1,
            arg=ArgKind.OPTIONAL_TEXT,
            examples=[
                ("switch", "Pick a path from the list"),
                ("switch quantization", "Switch directly to the quantization path"),
            ],
        ),
        # --- Sessions -------------------------------------------------------
        CommandSpec(
            name="session",
            group=SESSIONS,
            summary="Start, reopen, show, merge or link the recorded sessions of your work",
            syntax="session new|open|list|show|rename|delete|merge|link|unlink|restore ...",
            accepts="an action and a session name",
            cost=Cost.FREE,
            phase=1,
            arg=ArgKind.SUBCOMMAND,
            subcommands={
                "new": "session new <name>",
                "open": "session open <name>",
                "list": "session list [all]",
                "show": "session show",
                "rename": "session rename <new-name>",
                "delete": "session delete <name>",
                "merge": "session merge <a> <b> as <name>",
                "link": "session link <session> <path>",
                "unlink": "session unlink <session> <path>",
                "restore": "session restore <name>",
            },
            examples=[
                ("session new rag-week-1", "Record everything from now on in a session called rag-week-1"),
                ("session show", "The current session as a numbered timeline (#1, #2...)"),
                ("session merge week-1 week-2 as rag-course", "Combine two sessions in time order"),
            ],
        ),
        CommandSpec(
            name="note",
            group=SESSIONS,
            summary="Add your own note to the current session",
            syntax='note "<text>"',
            accepts="the note text",
            cost=Cost.FREE,
            phase=1,
            arg=ArgKind.TEXT,
            examples=[('note "retriever quality matters more than model size"', "Saved as the next session entry")],
        ),
        CommandSpec(
            name="pin",
            group=SESSIONS,
            summary="Mark the last output, or entry #n, as important for documents",
            syntax="pin [#n]",
            accepts="an optional session entry like #4",
            cost=Cost.FREE,
            phase=1,
            arg=ArgKind.RAW,
            examples=[("pin", "Pin the last output"), ("pin #4", "Pin session entry 4")],
        ),
        CommandSpec(
            name="recall",
            group=SESSIONS,
            summary="Find everything you covered on a concept, in this path's sessions or all",
            syntax="recall [all] <concept>",
            accepts="a concept, optionally preceded by all",
            cost=Cost.FREE,
            phase=1,
            arg=ArgKind.TEXT,
            examples=[
                ('recall "attention"', "Entries about attention in sessions linked to this path"),
                ('recall "attention" > doc "Everything I learned about attention"', "Turn them into a PDF"),
            ],
        ),
        # --- Discovery ------------------------------------------------------
        CommandSpec(
            name="scan",
            group=DISCOVERY,
            summary="The 3–5 most important AI updates from your sources (scan week: what is changing)",
            syntax="scan [week]",
            accepts="optionally week",
            cost=Cost.SMALL,
            phase=4,
            arg=ArgKind.SUBCOMMAND,
            subcommands={"week": "scan week"},
            subcommand_required=False,
            examples=[
                ("scan", "Top 3–5 updates from all sources"),
                ("scan > deep > [2]", "Today's updates, then a technical deep dive on item 2"),
                ("scan week > expand > [1]", "This week's trends, then everything about the first"),
            ],
        ),
        CommandSpec(
            name="focus",
            group=DISCOVERY,
            summary="Recent updates on one topic only",
            syntax="focus <topic>",
            accepts="a topic",
            cost=Cost.SMALL,
            phase=4,
            arg=ArgKind.TEXT,
            examples=[
                ('focus "agents"', "3–5 recent updates about agents"),
                ('focus "agents" > isolate > [1]', "Agent updates, then the core idea of the first"),
            ],
        ),
        CommandSpec(
            name="search",
            group=DISCOVERY,
            summary="Collect papers and posts on a topic into this path, with a cited summary",
            syntax='search "<topic>"',
            accepts="a topic",
            cost=Cost.FETCH,
            phase=2,
            arg=ArgKind.TEXT,
            examples=[
                ('search "quantization"', "Fetch papers on quantization into the active path"),
                (
                    'search "quantization" && foundation "quantization"',
                    "Collect papers, then show the prerequisite map",
                ),
            ],
        ),
        CommandSpec(
            name="source",
            group=DISCOVERY,
            summary="Follow, list or remove blogs and feeds",
            syntax="source add <url> | source list | source remove <name>",
            accepts="an action and a URL or source name",
            cost=Cost.FREE,
            phase=4,
            arg=ArgKind.SUBCOMMAND,
            subcommands={
                "add": "source add <url>",
                "list": "source list",
                "remove": "source remove <name>",
            },
            examples=[
                ("source add https://www.kdnuggets.com", "Find the site's feed and follow it"),
                ("source list", "Followed sources with last fetch time and status"),
            ],
        ),
        # --- Map ------------------------------------------------------------
        CommandSpec(
            name="foundation",
            group=MAP,
            summary="A concept's prerequisite map: what to learn first",
            syntax="foundation <topic> [--all]",
            accepts="a concept or reference",
            cost=Cost.FREE,
            phase=6,
            arg=ArgKind.TEXT,
            examples=[
                ('foundation "RAG"', "RAG in the centre with its numbered prerequisites"),
                ('foundation "RAG" > learn > [2]', "The map, then a beginner explanation of prerequisite 2"),
                ("foundation > [1.2]", "Drill into prerequisite 1.2 of the last map"),
                ('foundation "RAG" --all', "Also the suggested links one source names, marked"),
            ],
        ),
        CommandSpec(
            name="core",
            group=MAP,
            summary="The 4–6 key concepts of a domain",
            syntax="core <domain>",
            accepts="a domain",
            cost=Cost.FREE,
            phase=6,
            arg=ArgKind.TEXT,
            examples=[
                ('core "computer vision"', "The key ideas of computer vision"),
                ('core "computer vision" > teach > [1]', "Then a full lesson on the first"),
            ],
        ),
        CommandSpec(
            name="jargon",
            group=MAP,
            summary="The technical terms tied to a concept, with one-line meanings",
            syntax="jargon <concept>",
            accepts="a concept or reference",
            cost=Cost.FREE,
            phase=6,
            arg=ArgKind.TEXT,
            examples=[
                ('jargon "RAG"', "RAG's vocabulary: must know first, parts of it, related"),
                ('jargon "RAG" > explain [*]', "Then explain every term simply"),
                ('jargon "transformers" > deep [1-3]', "Deep explanations of the first three terms"),
            ],
        ),
        # --- Concepts -------------------------------------------------------
        CommandSpec(
            name="isolate",
            group=CONCEPT,
            summary="One idea, clearly: the core idea with 1–2 examples",
            syntax="isolate <concept> [--refresh]",
            accepts="a concept or reference",
            cost=Cost.SMALL,
            phase=7,
            arg=ArgKind.TEXT,
            examples=[
                ('isolate "embeddings"', "The core idea of embeddings, nothing else"),
                ('isolate "embeddings" > explain', "Then simplified further with analogies"),
            ],
        ),
        CommandSpec(
            name="learn",
            group=CONCEPT,
            summary="Beginner-friendly: what it is, how it works, an example, where it is used",
            syntax="learn <concept> [--refresh]",
            accepts="a concept or reference",
            cost=Cost.MID,
            phase=7,
            arg=ArgKind.TEXT,
            examples=[
                ('learn "attention"', "A friendly four-part explanation"),
                ('learn "attention" && working "attention"', "Then the step-by-step mechanics"),
            ],
        ),
        CommandSpec(
            name="explain",
            group=CONCEPT,
            summary="Simplify further: very simple terms and analogies",
            syntax="explain <concept> [--refresh]",
            accepts="a concept or reference",
            cost=Cost.SMALL,
            phase=7,
            arg=ArgKind.TEXT,
            examples=[
                ('explain "backpropagation"', "Backpropagation in very simple terms"),
                ('jargon "RAG" > explain [*]', "Explain every RAG term simply"),
            ],
        ),
        CommandSpec(
            name="deep",
            group=CONCEPT,
            summary="Technical depth, simple → intermediate → advanced (current context only)",
            syntax="deep <concept> [--refresh]",
            accepts="a concept or reference",
            cost=Cost.MID,
            phase=7,
            arg=ArgKind.TEXT,
            examples=[
                ('deep "attention"', "Attention from simple to advanced"),
                ('deep "attention" > isolate > [2.1]', "Then focus on one sub-idea"),
            ],
        ),
        CommandSpec(
            name="working",
            group=CONCEPT,
            summary="How it works in six short steps",
            syntax="working <concept> [--refresh]",
            accepts="a concept or reference",
            cost=Cost.MID,
            phase=7,
            arg=ArgKind.TEXT,
            examples=[
                ('working "RAG"', "RAG step by step"),
                ('expand "mixture of experts" > working', "Everything about MoE, then how it works"),
            ],
        ),
        CommandSpec(
            name="compare",
            group=CONCEPT,
            summary="Two ideas side by side",
            syntax="compare <A> vs <B>",
            accepts="two concepts separated by vs",
            cost=Cost.MID,
            phase=7,
            arg=ArgKind.COMPARE,
            examples=[
                ('compare "LoRA" vs "QLoRA"', "The differences in a table"),
                ('compare "LoRA" vs "QLoRA" > jargon', "Then the terms both rely on"),
            ],
        ),
        CommandSpec(
            name="ask",
            group=CONCEPT,
            summary="A free-form question answered from your path's sources",
            syntax='ask "<question>"',
            accepts="a question",
            cost=Cost.MID,
            phase=7,
            arg=ArgKind.TEXT,
            examples=[
                ('ask "why does RAG reduce hallucinations?"', "A grounded, cited answer"),
                ('ask "which retrievers work best for code?" > jargon', "Then the terms in the answer"),
            ],
        ),
        # --- Teaching -------------------------------------------------------
        CommandSpec(
            name="teach",
            group=TEACHING,
            summary="A guided lesson: definition, foundations in order, then the concept itself",
            syntax="teach <concept> [--direct] [--restart]   (then: continue, skip or stop)",
            accepts="a concept or reference",
            cost=Cost.LESSON,
            phase=8,
            arg=ArgKind.TEXT,
            examples=[
                ('teach "RAG"', "Definition, foundations in order, then RAG itself"),
                ('foundation "RAG" > teach > [1.2]', "Teach one prerequisite from its own foundations"),
                ('teach "RAG" > doc "RAG course"', "The whole lesson as a PDF"),
                ('teach "RAG" --direct', "Only RAG's direct foundations: a shorter course"),
                ('teach "RAG" --restart', "Start over instead of resuming where you stopped"),
            ],
        ),
        CommandSpec(
            name="continue",
            group=TEACHING,
            summary="The next lesson of the course in progress",
            syntax="continue",
            accepts="nothing",
            cost=Cost.LESSON,
            phase=8,
            arg=ArgKind.NONE,
            aliases=("next",),
            examples=[("continue", "Mark this lesson learned and show the next one")],
        ),
        CommandSpec(
            name="skip",
            group=TEACHING,
            summary="Skip the next lesson of the course in progress",
            syntax="skip",
            accepts="nothing",
            cost=Cost.LESSON,
            phase=8,
            arg=ArgKind.NONE,
            examples=[("skip", "Leave out the next lesson (no AI call for it) and show the one after")],
        ),
        CommandSpec(
            name="stop",
            group=TEACHING,
            summary="Pause the course in progress; teach or continue resumes it",
            syntax="stop",
            accepts="nothing",
            cost=Cost.FREE,
            phase=8,
            arg=ArgKind.NONE,
            examples=[("stop", "Pause here; your place is kept")],
        ),
        # --- Research -------------------------------------------------------
        CommandSpec(
            name="expand",
            group=RESEARCH,
            summary="Everything about a concept from all sources, as one explanation",
            syntax="expand <concept>",
            accepts="a concept or reference",
            cost=Cost.FETCH,
            phase=10,
            arg=ArgKind.TEXT,
            examples=[
                ('expand "mixture of experts"', "One combined, cited explanation"),
                ("scan week > expand > [1]", "Everything about this week's first trend"),
            ],
        ),
        CommandSpec(
            name="archive",
            group=RESEARCH,
            summary="How a field evolved: older foundational ideas over time",
            syntax="archive <domain>",
            accepts="a domain",
            cost=Cost.FETCH,
            phase=10,
            arg=ArgKind.TEXT,
            examples=[
                ('archive "NLP"', "Milestones of NLP and what came next"),
                ('archive "NLP" > deep > [3]', "Then depth on the third milestone"),
            ],
        ),
        CommandSpec(
            name="whatif",
            group=RESEARCH,
            summary="Does this idea already exist? Related work and a novelty status",
            syntax="whatif <idea>",
            accepts="an idea",
            cost=Cost.FETCH,
            phase=10,
            arg=ArgKind.TEXT,
            examples=[
                ('whatif "RAG with a prerequisite graph"', "Related work and a status with reasons"),
                ('whatif "RAG with a prerequisite graph" > expand > [2]', "Then everything about related work 2"),
            ],
        ),
        # --- Output ---------------------------------------------------------
        CommandSpec(
            name="doc",
            group=OUTPUT,
            summary="Make a PDF from this line's outputs, session entries or whole sessions",
            syntax='doc [session [journal] [name] | pinned | path | #a-#b] ["<title>"]',
            accepts="an optional scope and an optional title",
            cost=Cost.FREE,
            phase=9,
            arg=ArgKind.RAW,
            examples=[
                ('teach "RAG" > doc "RAG course"', "The lesson as a PDF"),
                ('doc session "RAG study notes"', "The whole session as study notes, foundations first"),
                ('doc session journal "Week 1"', "The session as a dated journal"),
                ('doc #3-#5 "Attention notes"', "Session entries 3 to 5"),
                ('doc path "Everything on RAG"', "Every session of this path as one set of study notes"),
            ],
        ),
    ]


# Housekeeping commands are not recorded as session entries on their own
# (`note` records itself as a note entry). See PLAN.md §3.9. `key` is never recorded.
UNRECORDED = frozenset({"help", "exit", "key", "path", "switch", "session", "note", "pin", "recall", "source"})


def build_registry() -> Registry:
    """All commands, with the handlers that exist so far attached."""
    from vectorscout.commands import builtin, concept, doc, keys, maps, research, scan, search, teach, workspace
    from vectorscout.commands import help as help_cmd

    registry = Registry(_specs())
    for spec in registry:
        spec.recorded = spec.name not in UNRECORDED
    registry.set_handler("help", help_cmd.cmd_help)
    registry.set_handler("exit", builtin.cmd_exit)
    for module in (workspace, search, scan, maps, concept, teach, research, doc, keys):
        for name, handler in module.HANDLERS.items():
            registry.set_handler(name, handler)
    return registry
