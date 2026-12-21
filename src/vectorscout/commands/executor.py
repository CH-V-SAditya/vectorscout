"""Run a parsed line: validation with failsafe, groups, chains, references.

See docs/API_FLOW.md §2 for the stages this implements.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from vectorscout.commands.context import (
    CommandContext,
    CommandError,
    ExitShell,
    Services,
    ShellState,
)
from vectorscout.commands.registry import BindError, BoundArgs, CommandSpec, NotBuiltYet
from vectorscout.guidance.suggestions import valid_suggestions
from vectorscout.rendering.citations import CitationError
from vectorscout.rendering.model import InvalidReference, Item, Output, combine
from vectorscout.syntax import Line, Op, Step

FAN_OUT_CONFIRM_ABOVE = 5


@dataclass
class StepResult:
    command: str
    status: str  # ok, failed, skipped, withheld
    output: Output | None = None
    message: str | None = None
    latency_ms: int = 0
    group_index: int = 0
    step_index: int = 0
    args: dict = field(default_factory=dict)
    target: str | None = None


@dataclass
class LineResult:
    steps: list[StepResult] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    stopped: str | None = None  # reason the whole line stopped early

    @property
    def status(self) -> str:
        if not self.steps or all(s.status != "ok" for s in self.steps):
            return "failed"
        if all(s.status == "ok" for s in self.steps) and not self.problems and not self.stopped:
            return "ok"
        return "partial"


@dataclass
class _Planned:
    step: Step
    spec: CommandSpec
    args: BoundArgs
    group_index: int
    step_index: int


class Executor:
    def __init__(
        self,
        services: Services,
        state: ShellState,
        show: Callable[[Output], None],
        message: Callable[[str, str], None],
        on_step: Callable[[StepResult], None] | None = None,
    ) -> None:
        self.services = services
        self.state = state
        self.show = show  # renders an output (may raise CitationError)
        self.message = message  # (text, tone)
        self.on_step = on_step  # usage log hook
        self._entry: object | None = None  # recorder handle of the line being run

    # -- validation -----------------------------------------------------------

    def _validate(self, line: Line) -> tuple[list[list[_Planned]], list[str]]:
        planned: list[list[_Planned]] = []
        problems: list[str] = []
        for g, group in enumerate(line.groups):
            items: list[_Planned] = []
            for s, step in enumerate(group.steps):
                spec = self.services.registry.get(step.name)
                if spec is None:
                    close = self.services.registry.close_matches(step.name, n=1)
                    hint = f" Did you mean `{close[0]}`?" if close else ""
                    problems.append(f"Unknown command `{step.name}`.{hint}")
                    continue
                try:
                    args = spec.bind(step, chained=s > 0)
                except BindError as exc:
                    problems.append(str(exc))
                    continue
                items.append(_Planned(step, spec, args, g, s))
            planned.append(items)
        return planned, problems

    # -- recording ------------------------------------------------------------

    def should_record(self, line: Line) -> bool:
        """A line is recorded when it contains at least one recorded command.

        Housekeeping (help, path, switch, session, pin, recall) is not recorded
        on its own, so `session new` never lands in an automatic session.
        """
        for step in line.steps:
            spec = self.services.registry.get(step.name)
            if spec is not None and spec.recorded:
                return True
        return False

    # -- running --------------------------------------------------------------

    def run_line(self, line: Line, typed_text: str | None = None, line_text: str | None = None) -> LineResult:
        """Run a line, recording it as one session entry when it should be recorded."""
        recorder = self.services.recorder
        if line.is_empty or recorder is None or not self.should_record(line):
            return self._run(line)
        before = self.state.last_output
        entry = recorder.begin_entry(typed_text or line_text or "", line_text)
        result: LineResult | None = None
        try:
            result = self._run(line, entry)
        finally:
            status = "failed" if result is None else result.status
            if result is not None and status == "failed" and any(
                s.message == "cancelled by user" for s in result.steps
            ):
                status = "cancelled"
            after = self.state.last_output
            recorder.end_entry(entry, status, after if after is not before else None)
        return result

    def _run(self, line: Line, entry: object | None = None) -> LineResult:
        self._entry = entry
        result = LineResult()
        if line.is_empty:
            return result

        planned, problems = self._validate(line)
        if problems:
            result.problems = problems
            first = line.first_step
            first_ok = bool(planned and planned[0] and planned[0][0].step is first)
            if not first_ok:
                self.message(" ".join(problems), "error")
                return result
            # Failsafe: run only the first command.
            planned = [[planned[0][0]]]
            connectors: list[Op] = []
        else:
            connectors = line.connectors

        line_outputs: list[Output] = []
        last_group_ok = True
        try:
            for g, group in enumerate(planned):
                if g > 0 and connectors[g - 1] is Op.AND and not last_group_ok:
                    for p in group:
                        skipped = StepResult(p.spec.name, "skipped", message="previous command failed",
                                             group_index=g, step_index=p.step_index)
                        result.steps.append(skipped)
                        self._notify(skipped)
                    last_group_ok = False
                    continue
                last_group_ok = self._run_group(group, result, line_outputs)
                if result.stopped:
                    break
        except ExitShell:
            raise
        finally:
            if problems:
                self.message("Only the first command ran: " + " ".join(problems), "warning")
        return result

    def _run_group(self, group: list[_Planned], result: LineResult, line_outputs: list[Output]) -> bool:
        previous = self.state.last_output
        for p in group:
            step_result = self._run_step(p, previous, line_outputs)
            result.steps.append(step_result)
            stopped = step_result.status == "stopped"
            if stopped:
                step_result.status = "failed"
                result.stopped = step_result.message
            self._notify(step_result)
            if stopped:
                return False
            if step_result.status != "ok":
                return False
            if step_result.output is not None and step_result.output.sets_context:
                previous = step_result.output
        return True

    def _notify(self, step_result: StepResult) -> None:
        recorder = self.services.recorder
        if recorder is not None and self._entry is not None:
            spec = self.services.registry.get(step_result.command)
            if spec is not None and not spec.recorded:  # e.g. `key` chained after `learn`: keep only that it ran
                step_result = replace(step_result, args={}, output=None, message=None)
            recorder.record_step(self._entry, step_result)
        if self.on_step:
            self.on_step(step_result)

    def _subjects(self, p: _Planned, previous: Output | None) -> list[tuple[Item | None, str | None]]:
        """The (item, subject) pairs this step runs on. Raises InvalidReference."""
        if p.step.target is not None:
            if previous is None:
                raise InvalidReference(p.step.target.text)
            return [(item, item.subject) for item in previous.resolve(p.step.target)]
        if p.args.text:
            return [(None, p.args.text)]
        if p.step_index > 0 and previous is not None:
            return [(None, previous.subject)]
        return [(None, None)]

    def _run_step(self, p: _Planned, previous: Output | None, line_outputs: list[Output]) -> StepResult:
        base = dict(command=p.spec.name, group_index=p.group_index, step_index=p.step_index,
                    args=p.args.as_dict(), target=p.step.target.text if p.step.target else None)
        started = time.perf_counter()

        def done(status: str, output: Output | None = None, message: str | None = None) -> StepResult:
            ms = int((time.perf_counter() - started) * 1000)
            return StepResult(status=status, output=output, message=message, latency_ms=ms, **base)

        try:
            subjects = self._subjects(p, previous)
        except InvalidReference:
            self.message("Invalid reference", "error")
            return done("stopped", message="Invalid reference")

        if p.spec.needs_subject and all(subject is None for _, subject in subjects):
            msg = f"`{p.spec.name}` needs {p.spec.accepts}. Usage: {p.spec.syntax}"
            self.message(msg, "error")
            return done("failed", message=msg)

        if len(subjects) > FAN_OUT_CONFIRM_ABOVE and p.spec.cost.uses_ai:
            question = (f"`{p.spec.name}` on {len(subjects)} items means up to {len(subjects)} AI calls "
                        f"({p.spec.cost.value} each). Continue?")
            if not self.services.ui.confirm(question):
                self.message("Cancelled.", "dim")
                return done("skipped", message="cancelled by user")

        outputs: list[Output] = []
        try:
            for item, subject in subjects:
                if p.spec.handler is None:
                    raise NotBuiltYet(p.spec)
                ctx = CommandContext(step=p.step, args=p.args, item=item, subject=subject,
                                     previous=previous, state=self.state, services=self.services,
                                     line_outputs=list(line_outputs))
                out = p.spec.handler(ctx)
                if out is not None:
                    outputs.append(out.finalize())
        except ExitShell:
            raise
        except NotBuiltYet as exc:
            self.message(str(exc), "warning")
            return done("failed", message=str(exc))
        except CommandError as exc:
            self.message(str(exc), "error")
            return done("failed", message=str(exc))
        except Exception as exc:  # keep the shell alive on unexpected errors
            msg = f"`{p.spec.name}` failed unexpectedly: {exc.__class__.__name__}: {exc}"
            self.message(msg, "error")
            return done("failed", message=msg)

        if not outputs:
            return done("ok")
        output = outputs[0] if len(outputs) == 1 else combine(p.spec.name, outputs)
        output.suggestions = valid_suggestions(output.suggestions, self.services.registry)
        try:
            self.show(output)
        except CitationError as exc:
            self.message(f"Output withheld: {exc}", "error")
            return done("withheld", output=output, message=str(exc))
        if output.sets_context:
            self.state.last_output = output
            line_outputs.append(output)
        return done("ok", output=output)
