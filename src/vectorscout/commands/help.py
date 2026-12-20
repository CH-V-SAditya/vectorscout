"""`help`: commands, combinators and examples, generated from the registry."""

from __future__ import annotations

from vectorscout.commands.catalog import GROUP_ORDER
from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.commands.examples import COMBINATORS, EXAMPLE_GROUPS, REFERENCES, TOP_EXAMPLES
from vectorscout.commands.registry import CommandSpec, Registry
from vectorscout.rendering.model import Note, Output, Paragraph, Table


def _status(spec: CommandSpec) -> str:
    return "ready" if spec.available else f"Phase {spec.phase}"


def _overview(registry: Registry) -> Output:
    out = Output(command="help", title="VectorScout commands")
    groups = registry.groups()
    for name in GROUP_ORDER:
        specs = groups.get(name, [])
        if not specs:
            continue
        out.blocks.append(
            Table(
                title=name,
                columns=["Command", "What it does", "Cost", "Status"],
                rows=[[s.syntax.split("   ")[0], s.summary, s.cost.value, _status(s)] for s in specs],
            )
        )
    out.blocks.append(
        Table(
            title="Combinators",
            columns=["Operator", "Meaning", "Example"],
            rows=[list(row) for row in COMBINATORS],
        )
    )
    out.blocks.append(Table(title="Useful combinations", columns=["Line", "What happens"],
                            rows=[list(row) for row in TOP_EXAMPLES]))
    out.blocks.append(
        Note("Not sure of a command? Type what you want in plain English, e.g. "
             "\"what do I need to know before learning RAG?\", and VectorScout proposes one.")
    )
    out.blocks.append(
        Note("The bottom-right corner shows the model tokens used today and the Tavily web searches used this "
             "month (1,000 free). They are counted on this computer only; a key also used elsewhere uses more.")
    )
    out.suggestions = ["help examples", "help combinators", "help teach"]
    return out


def _combinators() -> Output:
    out = Output(command="help", title="Combinators and references")
    out.blocks.append(Table(columns=["Operator", "Meaning", "Example"], rows=[list(r) for r in COMBINATORS]))
    out.blocks.append(Table(title="References", columns=["Form", "Points to"], rows=[list(r) for r in REFERENCES]))
    out.blocks.append(Paragraph(
        "A step after > without a reference works on the main subject of the previous output: "
        'isolate "embeddings" > explain.'))
    out.blocks.append(Paragraph(
        "Failsafe: if any part of a line is invalid, only the first command runs and the problem is "
        "reported. An unknown reference prints \"Invalid reference\" and nothing else runs."))
    out.blocks.append(Paragraph(
        "Cost guard: running a command on more than 5 items ([*], [1-3]) asks first, showing how many "
        "AI calls it will make."))
    out.suggestions = ["help examples"]
    return out


def _examples() -> Output:
    out = Output(command="help", title="Example combinations")
    for title, rows in EXAMPLE_GROUPS:
        out.blocks.append(Table(title=title, columns=["Line", "What happens"], rows=[list(r) for r in rows]))
    out.suggestions = ["help combinators"]
    return out


def _command(spec: CommandSpec) -> Output:
    out = Output(command="help", title=f"{spec.name}: {spec.summary}")
    rows = [
        ["Syntax", spec.syntax],
        ["Accepts", spec.accepts],
        ["Cost", spec.cost.value],
        ["Status", "ready" if spec.available else f"planned for Phase {spec.phase}"],
    ]
    if spec.aliases:
        rows.append(["Also", ", ".join(spec.aliases)])
    out.blocks.append(Table(columns=["", ""], rows=rows))
    if spec.subcommands:
        out.blocks.append(Table(title="Options", columns=["Form"], rows=[[v] for v in spec.subcommands.values()]))
    out.blocks.append(Table(title="Examples", columns=["Line", "What happens"], rows=[list(e) for e in spec.examples]))
    out.suggestions = ["help examples", "help combinators"]
    return out


def cmd_help(ctx: CommandContext) -> Output:
    registry = ctx.services.registry
    topic = (ctx.subject or "").strip().lower()
    if not topic:
        return _overview(registry)
    if topic in ("combinators", "combinator", "operators", "references"):
        return _combinators()
    if topic in ("examples", "example", "combinations"):
        return _examples()
    spec = registry.get(topic.split()[0])
    if spec is None:
        close = registry.close_matches(topic.split()[0])
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise CommandError(f"No help topic '{topic}'.{hint} Try `help` for the full list.")
    return _command(spec)

