"""Directed Acyclic Graph (DAG) for task prerequisite dependencies.

Edge semantics: prerequisite_id -> dependent_id
Meaning `prerequisite_id` must be completed before `dependent_id` is ready.

Time Complexities:
- add_dependency (with cycle check): O(V + E)
- remove_dependency:                 O(1) amortized
- topological_sort (Kahn's):         O((V + E) log V) with priority tie-break
- is_ready:                          O(deg_in(v))
"""

from __future__ import annotations

from typing import Any, Callable, Optional
from .min_heap import IndexedMinHeap


class CycleError(ValueError):
    """Raised when adding a dependency would introduce a cycle in the DAG."""


class DependencyGraph:
    """Adjacency-list DAG tracking task prerequisites and downstream dependents."""

    def __init__(self) -> None:
        self._nodes: set[str] = set()
        self._dependents: dict[str, set[str]] = {}     # u -> {v where u must precede v}
        self._prerequisites: dict[str, set[str]] = {}  # v -> {u that must precede v}

    def add_node(self, task_id: str) -> None:
        if task_id not in self._nodes:
            self._nodes.add(task_id)
            self._dependents[task_id] = set()
            self._prerequisites[task_id] = set()

    def remove_node(self, task_id: str) -> None:
        if task_id not in self._nodes:
            return
        for prereq in list(self._prerequisites.get(task_id, ())):
            self._dependents[prereq].discard(task_id)
        for dep in list(self._dependents.get(task_id, ())):
            self._prerequisites[dep].discard(task_id)
        self._nodes.discard(task_id)
        self._dependents.pop(task_id, None)
        self._prerequisites.pop(task_id, None)

    def has_path(self, start: str, target: str) -> bool:
        """DFS reachability check: can we reach target following edges from start?"""
        if start == target:
            return True
        stack = [start]
        visited: set[str] = set()
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            for nxt in self._dependents.get(cur, ()):
                if nxt == target:
                    return True
                if nxt not in visited:
                    stack.append(nxt)
        return False

    def add_dependency(self, prerequisite_id: str, dependent_id: str) -> None:
        """Add directed edge prerequisite_id -> dependent_id, rejecting cycles."""
        if prerequisite_id == dependent_id:
            raise CycleError("A task cannot depend on itself.")
        self.add_node(prerequisite_id)
        self.add_node(dependent_id)
        if prerequisite_id in self._prerequisites[dependent_id]:
            return
        # Adding prereq -> dep creates a cycle iff dep can already reach prereq
        if self.has_path(dependent_id, prerequisite_id):
            raise CycleError(
                f"Adding dependency {prerequisite_id} -> {dependent_id} creates a cycle."
            )
        self._dependents[prerequisite_id].add(dependent_id)
        self._prerequisites[dependent_id].add(prerequisite_id)

    def remove_dependency(self, prerequisite_id: str, dependent_id: str) -> None:
        if prerequisite_id in self._dependents:
            self._dependents[prerequisite_id].discard(dependent_id)
        if dependent_id in self._prerequisites:
            self._prerequisites[dependent_id].discard(prerequisite_id)

    def get_prerequisites(self, task_id: str) -> list[str]:
        return sorted(self._prerequisites.get(task_id, set()))

    def get_dependents(self, task_id: str) -> list[str]:
        return sorted(self._dependents.get(task_id, set()))

    def get_blocking_prerequisites(
        self, task_id: str, completed_ids: set[str]
    ) -> list[str]:
        return sorted(
            p for p in self._prerequisites.get(task_id, set()) if p not in completed_ids
        )

    def is_ready(self, task_id: str, completed_ids: set[str]) -> bool:
        return len(self.get_blocking_prerequisites(task_id, completed_ids)) == 0

    def topological_sort(
        self,
        subset: Optional[set[str]] = None,
        score_fn: Optional[Callable[[str], tuple[float, str, str]]] = None,
    ) -> list[str]:
        """Priority-weighted Kahn's algorithm returning a valid execution order.

        Uses our custom IndexedMinHeap so ready tasks are always emitted in
        highest-urgency order while strictly obeying prerequisite edges.
        """
        active = set(subset) if subset is not None else set(self._nodes)
        in_degree: dict[str, int] = {nid: 0 for nid in active}

        for nid in active:
            for prereq in self._prerequisites.get(nid, ()):
                if prereq in active:
                    in_degree[nid] += 1

        pq = IndexedMinHeap()
        for nid, deg in in_degree.items():
            if deg == 0:
                prio = score_fn(nid) if score_fn else (0.0, "", nid)
                pq.push(nid, prio)

        order: list[str] = []
        while not pq.is_empty():
            popped = pq.pop()
            if popped is None:
                break
            u, _ = popped
            order.append(u)
            for v in self._dependents.get(u, ()):
                if v in active:
                    in_degree[v] -= 1
                    if in_degree[v] == 0:
                        prio = score_fn(v) if score_fn else (0.0, "", v)
                        pq.push(v, prio)

        if len(order) != len(active):
            raise CycleError("Graph contains a cycle; topological ordering undefined.")
        return order

    def edge_count(self) -> int:
        return sum(len(vs) for vs in self._dependents.values())

    def clear(self) -> None:
        self._nodes.clear()
        self._dependents.clear()
        self._prerequisites.clear()

    def to_snapshot(
        self,
        completed_ids: set[str],
        label_fn: Optional[Callable[[str], str]] = None,
        score_fn: Optional[Callable[[str], tuple[float, str, str]]] = None,
    ) -> dict[str, Any]:
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, str]] = []
        for nid in sorted(self._nodes):
            blocking = self.get_blocking_prerequisites(nid, completed_ids)
            if nid in completed_ids:
                state = "completed"
            elif blocking:
                state = "blocked"
            else:
                state = "ready"
            nodes.append(
                {
                    "id": nid,
                    "label": label_fn(nid) if label_fn else nid,
                    "state": state,
                    "in_degree": len(self._prerequisites.get(nid, set())),
                    "out_degree": len(self._dependents.get(nid, set())),
                    "blocking": blocking,
                }
            )
            for v in sorted(self._dependents.get(nid, ())):
                edges.append({"from": nid, "to": v})

        topo_active = [n for n in self._nodes if n not in completed_ids]
        topo_order = self.topological_sort(set(topo_active), score_fn=score_fn)

        return {
            "node_count": len(self._nodes),
            "edge_count": self.edge_count(),
            "nodes": nodes,
            "edges": edges,
            "topological_order": topo_order,
        }
