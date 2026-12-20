"""Learning order over a concept's prerequisite subgraph: cycles, redundant links, order (PLAN.md §6.2).

Plain Python instead of NetworkX: a `foundation` subgraph has tens of nodes,
and the import would cost more than the work.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Edge:
    pre: str  # must be understood before `post`
    post: str
    confidence: float


def _graph(edges: Iterable[Edge]) -> dict[str, dict[str, Edge]]:
    out: dict[str, dict[str, Edge]] = defaultdict(dict)
    for e in edges:
        out[e.pre][e.post] = e
    return out


def find_cycle(edges: Iterable[Edge]) -> list[Edge] | None:
    """One cycle (its edges), or None."""
    succ = _graph(edges)
    state: dict[str, int] = {}  # 1 on the current path, 2 finished
    stack: list[Edge] = []

    def visit(node: str) -> list[Edge] | None:
        state[node] = 1
        for nxt, edge in sorted(succ.get(node, {}).items()):
            if state.get(nxt) == 1:
                start = next((i for i, e in enumerate(stack) if e.pre == nxt), len(stack))
                return [*stack[start:], edge]
            if nxt not in state:
                stack.append(edge)
                found = visit(nxt)
                if found:
                    return found
                stack.pop()
        state[node] = 2
        return None

    for node in sorted(succ):
        if node not in state:
            found = visit(node)
            if found:
                return found
    return None


def break_cycles(edges: Iterable[Edge]) -> tuple[list[Edge], list[Edge]]:
    """(kept, dropped): the weakest link of each cycle is dropped until none is left."""
    kept = list(edges)
    dropped: list[Edge] = []
    while (cycle := find_cycle(kept)) is not None:
        weakest = min(cycle, key=lambda e: (e.confidence, e.pre, e.post))
        kept.remove(weakest)
        dropped.append(weakest)
    return kept, dropped


def depths(target: str, edges: Iterable[Edge]) -> dict[str, int]:
    """Shortest number of links from each prerequisite up to the target (the target is 0)."""
    pred: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        pred[e.post].append(e.pre)
    out = {target: 0}
    queue = deque([target])
    while queue:
        node = queue.popleft()
        for p in pred.get(node, []):
            if p not in out:
                out[p] = out[node] + 1
                queue.append(p)
    return out


def reduce(edges: Iterable[Edge]) -> list[Edge]:
    """Drop a link A → C when another route A → … → C exists (the tree shows it once). Needs no cycles."""
    edges = list(edges)
    succ = _graph(edges)

    def reachable_without(start: str, skip: Edge) -> set[str]:
        seen: set[str] = set()
        todo = [n for n, e in succ.get(start, {}).items() if e is not skip]
        while todo:
            node = todo.pop()
            if node not in seen:
                seen.add(node)
                todo.extend(succ.get(node, {}))
        return seen

    return [e for e in edges if e.post not in reachable_without(e.pre, e)]


def learning_order(target: str, edges: Iterable[Edge]) -> list[str]:
    """Every concept in the subgraph, each after its prerequisites, the target last.

    Among concepts that are ready, the deepest foundation comes first, then the strongest link."""
    kept, _ = break_cycles(edges)
    level = depths(target, kept)
    nodes = set(level)
    kept = [e for e in kept if e.pre in nodes and e.post in nodes]
    indegree = {n: 0 for n in nodes}
    succ: dict[str, list[str]] = defaultdict(list)
    strength: dict[str, float] = defaultdict(float)
    for e in kept:
        indegree[e.post] += 1
        succ[e.pre].append(e.post)
        strength[e.pre] = max(strength[e.pre], e.confidence)
    ready = [n for n, d in indegree.items() if d == 0]
    order: list[str] = []
    while ready:
        ready.sort(key=lambda n: (n == target, -level[n], -strength[n], n))
        node = ready.pop(0)
        order.append(node)
        for nxt in succ.get(node, []):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    return order


def order_set(nodes: list[str], before: Iterable[tuple[str, str]]) -> list[str]:
    """Order `nodes` so that each comes after the ones it builds on; otherwise keep their given order.

    `before` holds (a, b) pairs: a must come before b. Nodes caught in a cycle keep their given order."""
    position = {n: i for i, n in enumerate(nodes)}
    succ: dict[str, set[str]] = defaultdict(set)
    indegree = dict.fromkeys(nodes, 0)
    for a, b in before:
        if a in position and b in position and a != b and b not in succ[a]:
            succ[a].add(b)
            indegree[b] += 1
    ready = [n for n in nodes if indegree[n] == 0]
    out: list[str] = []
    while ready:
        ready.sort(key=position.__getitem__)
        node = ready.pop(0)
        out.append(node)
        for nxt in succ[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    placed = set(out)
    return out + [n for n in nodes if n not in placed]


def direct_links(pairs: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """Drop (a, c) when a path a → b → … → c also exists: a map shows only the steps between neighbours."""
    pairs = sorted(set(pairs))
    succ: dict[str, set[str]] = defaultdict(set)
    for a, b in pairs:
        succ[a].add(b)

    def reaches(start: str, goal: str, skip: tuple[str, str]) -> bool:
        seen, todo = {start}, [n for n in succ[start] if (start, n) != skip]
        while todo:
            node = todo.pop()
            if node == goal:
                return True
            if node not in seen:
                seen.add(node)
                todo.extend(succ[node])
        return False

    return [(a, b) for a, b in pairs if not reaches(a, b, (a, b))]
