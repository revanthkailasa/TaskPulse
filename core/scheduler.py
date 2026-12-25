"""Smart Task Management and Priority Scheduler engine.

Coordinates six custom data structures in lockstep:
1. HashMap[str, Task]        -> O(1) task lookup by ID
2. IndexedMinHeap            -> O(log n) urgency scheduling & reprioritization
3. HistoryDoublyLinkedList   -> O(1) cursor-based Undo / Redo & audit log
4. CircularQueue             -> O(1) FIFO dispatch / execution buffer
5. PrefixTrie                -> O(m + k) prefix search & autocomplete
6. DependencyGraph (DAG)     -> Cycle-safe prerequisite tracking & topo sort
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Optional

from .dependency_graph import CycleError, DependencyGraph
from .hash_map import HashMap
from .history_dll import HistoryDoublyLinkedList, HistoryEntry
from .min_heap import HeapPriority, IndexedMinHeap
from .models import Task, VALID_STATUSES, compute_urgency_score, parse_iso_datetime, utc_now_iso
from .queue import CircularQueue
from .trie import PrefixTrie


class TaskNotFoundError(KeyError):
    """Raised when a task ID does not exist in the HashMap."""


class SmartTaskScheduler:
    """Thread-safe task scheduler backed by six hand-crafted data structures."""

    def __init__(self, storage_path: Optional[Path] = None, auto_seed: bool = True) -> None:
        self._lock = RLock()
        self.storage_path = Path(storage_path) if storage_path else None

        # Core Data Structures
        self.tasks: HashMap[str, Task] = HashMap(initial_capacity=16)
        self.priority_heap = IndexedMinHeap()
        self.history = HistoryDoublyLinkedList(max_entries=100)
        self.exec_queue = CircularQueue(capacity=8)
        self.search_trie = PrefixTrie()
        self.dep_graph = DependencyGraph()

        self._next_seq = 1

        if self.storage_path and self.storage_path.exists():
            self.load()
        elif auto_seed:
            self.seed_sample_data()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _gen_task_id(self) -> str:
        tid = f"T-{self._next_seq:03d}"
        self._next_seq += 1
        while tid in self.tasks:
            tid = f"T-{self._next_seq:03d}"
            self._next_seq += 1
        return tid

    def _completed_ids(self) -> set[str]:
        return {tid for tid, t in self.tasks.items() if t.status == "completed"}

    def _score_info(self, task: Task, completed_ids: Optional[set[str]] = None) -> dict[str, Any]:
        done = completed_ids if completed_ids is not None else self._completed_ids()
        blocking = self.dep_graph.get_blocking_prerequisites(task.id, done)
        return compute_urgency_score(
            priority=task.priority,
            deadline_iso=task.deadline,
            estimated_minutes=task.estimated_minutes,
            status=task.status,
            blocking_count=len(blocking),
        )

    def _heap_priority(self, task: Task, completed_ids: Optional[set[str]] = None) -> HeapPriority:
        info = self._score_info(task, completed_ids=completed_ids)
        return (float(info["score"]), task.deadline, task.id)

    def _recompute_heap_for(self, task_ids: Optional[list[str]] = None) -> None:
        done = self._completed_ids()
        targets = task_ids if task_ids is not None else list(self.tasks.keys())
        for tid in targets:
            task = self.tasks.get(tid)
            if task is None or task.status == "completed":
                self.priority_heap.remove(tid)
            else:
                self.priority_heap.update_key(tid, self._heap_priority(task, done))

    def _capture_full_task_state(self, task_id: str) -> Optional[dict[str, Any]]:
        task = self.tasks.get(task_id)
        if task is None:
            return None
        return {
            "task": task.to_dict(),
            "prerequisites": self.dep_graph.get_prerequisites(task_id),
            "dependents": self.dep_graph.get_dependents(task_id),
            "in_queue": task_id in self.exec_queue,
        }

    def _apply_task_state(self, state: Optional[dict[str, Any]], fallback_id: str) -> None:
        """Restore a single task + its dependency edges across all structures."""
        if state is None:
            self._remove_task_raw(fallback_id)
            return

        task = Task.from_dict(state["task"])
        self.tasks.set(task.id, task)
        self.search_trie.index_task(task.id, task.title, task.tags)
        self.dep_graph.add_node(task.id)

        # Clear old edges touching this task and re-attach valid edges
        for old_p in self.dep_graph.get_prerequisites(task.id):
            self.dep_graph.remove_dependency(old_p, task.id)
        for old_d in self.dep_graph.get_dependents(task.id):
            self.dep_graph.remove_dependency(task.id, old_d)

        for p in state.get("prerequisites", []):
            if p in self.tasks:
                try:
                    self.dep_graph.add_dependency(p, task.id)
                except CycleError:
                    pass
        for d in state.get("dependents", []):
            if d in self.tasks:
                try:
                    self.dep_graph.add_dependency(task.id, d)
                except CycleError:
                    pass

        if state.get("in_queue") and task.status != "completed":
            self.exec_queue.enqueue(task.id)
        else:
            self.exec_queue.remove(task.id)

        self._recompute_heap_for()

    def _remove_task_raw(self, task_id: str) -> None:
        self.tasks.delete(task_id)
        self.priority_heap.remove(task_id)
        self.search_trie.remove_task(task_id)
        self.dep_graph.remove_node(task_id)
        self.exec_queue.remove(task_id)
        self._recompute_heap_for()

    def _record_history(
        self,
        action: str,
        task_id: str,
        task_title: str,
        summary: str,
        before_state: Optional[dict[str, Any]],
        after_state: Optional[dict[str, Any]],
        metadata: Optional[dict[str, Any]] = None,
    ) -> HistoryEntry:
        entry = HistoryEntry(
            entry_id=f"H-{uuid.uuid4().hex[:6].upper()}",
            action=action,
            task_id=task_id,
            task_title=task_title,
            summary=summary,
            timestamp=utc_now_iso(),
            before_state=before_state,
            after_state=after_state,
            metadata=metadata or {},
        )
        self.history.record(entry)
        return entry

    def _serialize_task_view(self, task: Task, done: Optional[set[str]] = None) -> dict[str, Any]:
        completed = done if done is not None else self._completed_ids()
        score_info = self._score_info(task, completed)
        prereqs = self.dep_graph.get_prerequisites(task.id)
        dependents = self.dep_graph.get_dependents(task.id)
        blocking = self.dep_graph.get_blocking_prerequisites(task.id, completed)
        view = task.to_dict()
        view.update(
            {
                "urgency_score": score_info["score"],
                "hours_left": score_info["hours_left"],
                "urgency_band": score_info["urgency_band"],
                "score_breakdown": score_info["breakdown"],
                "prerequisites": prereqs,
                "dependents": dependents,
                "blocking_prerequisites": blocking,
                "is_ready": task.status != "completed" and len(blocking) == 0,
                "in_queue": task.id in self.exec_queue,
            }
        )
        return view

    # ------------------------------------------------------------------
    # CRUD & Task Operations
    # ------------------------------------------------------------------
    def create_task(
        self,
        title: str,
        deadline: str,
        priority: int = 3,
        description: str = "",
        category: str = "General",
        estimated_minutes: int = 30,
        tags: Optional[list[str]] = None,
        prerequisites: Optional[list[str]] = None,
        status: str = "todo",
        record_history: bool = True,
        save: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            clean_title = (title or "").strip()
            if not clean_title:
                raise ValueError("Task title is required.")
            deadline_iso = parse_iso_datetime(deadline).isoformat()
            prio = max(1, min(5, int(priority)))
            est = max(5, int(estimated_minutes))
            clean_tags = sorted({str(t).strip().lower() for t in (tags or []) if str(t).strip()})
            norm_status = status if status in VALID_STATUSES else "todo"
            task_id = self._gen_task_id()

            # Validate prerequisites before mutating
            valid_prereqs: list[str] = []
            for pid in prerequisites or []:
                if pid not in self.tasks:
                    raise TaskNotFoundError(f"Prerequisite task '{pid}' not found.")
                if pid not in valid_prereqs:
                    valid_prereqs.append(pid)

            now_iso = utc_now_iso()
            task = Task(
                id=task_id,
                title=clean_title,
                description=(description or "").strip(),
                category=(category or "General").strip() or "General",
                priority=prio,
                deadline=deadline_iso,
                estimated_minutes=est,
                status=norm_status,
                tags=clean_tags,
                created_at=now_iso,
                updated_at=now_iso,
                completed_at=now_iso if norm_status == "completed" else None,
            )

            self.tasks.set(task_id, task)
            self.search_trie.index_task(task_id, task.title, task.tags)
            self.dep_graph.add_node(task_id)
            for pid in valid_prereqs:
                self.dep_graph.add_dependency(pid, task_id)

            self._recompute_heap_for()

            if record_history:
                after = self._capture_full_task_state(task_id)
                self._record_history(
                    action="CREATE",
                    task_id=task_id,
                    task_title=task.title,
                    summary=f"Created P{task.priority} task '{task.title}' ({task.category})",
                    before_state=None,
                    after_state=after,
                )

            if save:
                self.save()
            return self._serialize_task_view(task)

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"Task '{task_id}' not found.")
            return self._serialize_task_view(task)

    def update_task(self, task_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"Task '{task_id}' not found.")

            before = self._capture_full_task_state(task_id)
            changes: list[str] = []

            if "title" in updates:
                new_title = str(updates["title"]).strip()
                if not new_title:
                    raise ValueError("Task title cannot be empty.")
                if new_title != task.title:
                    changes.append(f"title→'{new_title}'")
                    task.title = new_title

            if "description" in updates:
                task.description = str(updates["description"]).strip()

            if "category" in updates:
                new_cat = str(updates["category"]).strip() or "General"
                if new_cat != task.category:
                    changes.append(f"category→{new_cat}")
                    task.category = new_cat

            if "priority" in updates:
                new_prio = max(1, min(5, int(updates["priority"])))
                if new_prio != task.priority:
                    changes.append(f"P{task.priority}→P{new_prio}")
                    task.priority = new_prio

            if "deadline" in updates:
                new_dl = parse_iso_datetime(str(updates["deadline"])).isoformat()
                if new_dl != task.deadline:
                    changes.append("deadline updated")
                    task.deadline = new_dl

            if "estimated_minutes" in updates:
                new_est = max(5, int(updates["estimated_minutes"]))
                if new_est != task.estimated_minutes:
                    changes.append(f"est→{new_est}m")
                    task.estimated_minutes = new_est

            if "tags" in updates:
                raw_tags = updates["tags"]
                if isinstance(raw_tags, str):
                    raw_tags = [t for t in raw_tags.split(",")]
                task.tags = sorted({str(t).strip().lower() for t in raw_tags if str(t).strip()})
                changes.append("tags updated")

            if "status" in updates:
                new_status = str(updates["status"])
                if new_status not in VALID_STATUSES:
                    raise ValueError(f"Invalid status '{new_status}'.")
                if new_status != task.status:
                    changes.append(f"{task.status}→{new_status}")
                    task.status = new_status
                    task.completed_at = utc_now_iso() if new_status == "completed" else None
                    if new_status == "completed":
                        self.exec_queue.remove(task_id)

            if "prerequisites" in updates:
                desired = list(dict.fromkeys(str(p) for p in updates["prerequisites"]))
                for pid in desired:
                    if pid not in self.tasks:
                        raise TaskNotFoundError(f"Prerequisite task '{pid}' not found.")
                current = set(self.dep_graph.get_prerequisites(task_id))
                desired_set = set(desired)
                # Test additions carefully with rollback on CycleError
                added: list[str] = []
                try:
                    for pid in desired_set - current:
                        self.dep_graph.add_dependency(pid, task_id)
                        added.append(pid)
                except CycleError:
                    for pid in added:
                        self.dep_graph.remove_dependency(pid, task_id)
                    raise
                for pid in current - desired_set:
                    self.dep_graph.remove_dependency(pid, task_id)
                if current != desired_set:
                    changes.append("dependencies updated")

            task.updated_at = utc_now_iso()
            self.tasks.set(task_id, task)
            self.search_trie.index_task(task_id, task.title, task.tags)
            self._recompute_heap_for()

            after = self._capture_full_task_state(task_id)
            summary = (
                f"Updated '{task.title}': {', '.join(changes)}"
                if changes
                else f"Updated '{task.title}'"
            )
            self._record_history(
                action="UPDATE",
                task_id=task_id,
                task_title=task.title,
                summary=summary,
                before_state=before,
                after_state=after,
            )
            self.save()
            return self._serialize_task_view(task)

    def complete_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"Task '{task_id}' not found.")
            if task.status == "completed":
                return self._serialize_task_view(task)

            before = self._capture_full_task_state(task_id)
            now_iso = utc_now_iso()
            task.status = "completed"
            task.completed_at = now_iso
            task.updated_at = now_iso
            self.exec_queue.remove(task_id)
            self._recompute_heap_for()

            unlocked = [
                dep_id
                for dep_id in self.dep_graph.get_dependents(task_id)
                if (t := self.tasks.get(dep_id)) is not None
                and t.status != "completed"
                and self.dep_graph.is_ready(dep_id, self._completed_ids())
            ]
            after = self._capture_full_task_state(task_id)
            extra = f" (unlocked {', '.join(unlocked)})" if unlocked else ""
            self._record_history(
                action="COMPLETE",
                task_id=task_id,
                task_title=task.title,
                summary=f"Completed '{task.title}'{extra}",
                before_state=before,
                after_state=after,
                metadata={"unlocked": unlocked},
            )
            self.save()
            return self._serialize_task_view(task)

    def reopen_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"Task '{task_id}' not found.")
            before = self._capture_full_task_state(task_id)
            task.status = "todo"
            task.completed_at = None
            task.updated_at = utc_now_iso()
            self._recompute_heap_for()
            after = self._capture_full_task_state(task_id)
            self._record_history(
                action="REOPEN",
                task_id=task_id,
                task_title=task.title,
                summary=f"Reopened '{task.title}'",
                before_state=before,
                after_state=after,
            )
            self.save()
            return self._serialize_task_view(task)

    def delete_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"Task '{task_id}' not found.")
            before = self._capture_full_task_state(task_id)
            title = task.title
            self._remove_task_raw(task_id)
            self._record_history(
                action="DELETE",
                task_id=task_id,
                task_title=title,
                summary=f"Deleted '{title}'",
                before_state=before,
                after_state=None,
            )
            self.save()
            return {"deleted": task_id, "title": title}

    def add_dependency(self, prerequisite_id: str, dependent_id: str) -> dict[str, Any]:
        with self._lock:
            if prerequisite_id not in self.tasks:
                raise TaskNotFoundError(f"Prerequisite task '{prerequisite_id}' not found.")
            dep_task = self.tasks.get(dependent_id)
            if dep_task is None:
                raise TaskNotFoundError(f"Dependent task '{dependent_id}' not found.")

            before = self._capture_full_task_state(dependent_id)
            self.dep_graph.add_dependency(prerequisite_id, dependent_id)
            self._recompute_heap_for()
            after = self._capture_full_task_state(dependent_id)
            self._record_history(
                action="DEP_ADD",
                task_id=dependent_id,
                task_title=dep_task.title,
                summary=f"Added prerequisite {prerequisite_id} → {dependent_id}",
                before_state=before,
                after_state=after,
            )
            self.save()
            return self._serialize_task_view(dep_task)

    def remove_dependency(self, prerequisite_id: str, dependent_id: str) -> dict[str, Any]:
        with self._lock:
            dep_task = self.tasks.get(dependent_id)
            if dep_task is None:
                raise TaskNotFoundError(f"Task '{dependent_id}' not found.")
            before = self._capture_full_task_state(dependent_id)
            self.dep_graph.remove_dependency(prerequisite_id, dependent_id)
            self._recompute_heap_for()
            after = self._capture_full_task_state(dependent_id)
            self._record_history(
                action="DEP_REMOVE",
                task_id=dependent_id,
                task_title=dep_task.title,
                summary=f"Removed prerequisite {prerequisite_id} → {dependent_id}",
                before_state=before,
                after_state=after,
            )
            self.save()
            return self._serialize_task_view(dep_task)

    # ------------------------------------------------------------------
    # Undo / Redo (Doubly Linked List cursor navigation)
    # ------------------------------------------------------------------
    def undo(self) -> dict[str, Any]:
        with self._lock:
            entry = self.history.undo()
            if entry is None:
                return {"ok": False, "message": "Nothing to undo.", "history": self.history.to_snapshot()}
            self._apply_task_state(entry.before_state, entry.task_id)
            self.save()
            return {
                "ok": True,
                "reverted": entry.to_dict(),
                "message": f"Undid: {entry.summary}",
                "history": self.history.to_snapshot(),
            }

    def redo(self) -> dict[str, Any]:
        with self._lock:
            entry = self.history.redo()
            if entry is None:
                return {"ok": False, "message": "Nothing to redo.", "history": self.history.to_snapshot()}
            self._apply_task_state(entry.after_state, entry.task_id)
            self.save()
            return {
                "ok": True,
                "reapplied": entry.to_dict(),
                "message": f"Redid: {entry.summary}",
                "history": self.history.to_snapshot(),
            }

    # ------------------------------------------------------------------
    # Querying, Priority Heap Dispatch & Circular Queue
    # ------------------------------------------------------------------
    def list_tasks(
        self,
        status: Optional[str] = None,
        category: Optional[str] = None,
        priority: Optional[int] = None,
        ready_only: bool = False,
        query: Optional[str] = None,
        sort_by: str = "urgency",
    ) -> list[dict[str, Any]]:
        with self._lock:
            self._recompute_heap_for()
            done = self._completed_ids()
            matched_ids: Optional[set[str]] = None
            if query and query.strip():
                trie_hits = set(self.search_trie.search_prefix(query))
                # Also match exact ID prefix directly via HashMap keys
                q_low = query.strip().lower()
                for tid in self.tasks.keys():
                    if tid.lower().startswith(q_low):
                        trie_hits.add(tid)
                matched_ids = trie_hits

            views: list[dict[str, Any]] = []
            for tid, task in self.tasks.items():
                if matched_ids is not None and tid not in matched_ids:
                    continue
                if status and status != "all" and task.status != status:
                    continue
                if category and category != "all" and task.category.lower() != category.lower():
                    continue
                if priority is not None and task.priority != int(priority):
                    continue
                view = self._serialize_task_view(task, done)
                if ready_only and not view["is_ready"]:
                    continue
                views.append(view)

            if sort_by == "deadline":
                views.sort(key=lambda v: (v["status"] == "completed", v["deadline"], v["urgency_score"]))
            elif sort_by == "priority":
                views.sort(key=lambda v: (v["status"] == "completed", v["priority"], v["urgency_score"]))
            elif sort_by == "title":
                views.sort(key=lambda v: (v["status"] == "completed", v["title"].lower()))
            else:
                views.sort(key=lambda v: (v["status"] == "completed", v["urgency_score"], v["deadline"]))
            return views

    def search_autocomplete(self, prefix: str, limit: int = 8) -> dict[str, Any]:
        with self._lock:
            suggestions = self.search_trie.autocomplete(prefix, limit=limit)
            ids = self.search_trie.search_prefix(prefix) if prefix.strip() else []
            done = self._completed_ids()
            matches = [
                self._serialize_task_view(t, done)
                for tid in ids
                if (t := self.tasks.get(tid)) is not None
            ]
            matches.sort(key=lambda v: (v["status"] == "completed", v["urgency_score"]))
            return {
                "query": prefix,
                "suggestions": suggestions,
                "matches": matches,
                "trie_preview": self.search_trie.to_snapshot(prefix=prefix, max_nodes=35),
            }

    def peek_next_best(self) -> Optional[dict[str, Any]]:
        """Return highest-urgency unblocked active task without mutating state."""
        with self._lock:
            self._recompute_heap_for()
            done = self._completed_ids()
            for tid, _ in self.priority_heap.sorted_items():
                task = self.tasks.get(tid)
                if task and task.status != "completed" and self.dep_graph.is_ready(tid, done):
                    return self._serialize_task_view(task, done)
            return None

    def enqueue_ready_tasks(self, count: int = 3) -> dict[str, Any]:
        """Pull top `count` ready tasks from the Min-Heap into the Circular Queue."""
        with self._lock:
            self._recompute_heap_for()
            done = self._completed_ids()
            added: list[str] = []
            for tid, _ in self.priority_heap.sorted_items():
                if len(added) >= max(1, count):
                    break
                task = self.tasks.get(tid)
                if (
                    task
                    and task.status != "completed"
                    and tid not in self.exec_queue
                    and self.dep_graph.is_ready(tid, done)
                ):
                    if self.exec_queue.enqueue(tid):
                        added.append(tid)
            self.save()
            return {
                "enqueued": added,
                "queue": self.get_queue_view(),
            }

    def enqueue_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"Task '{task_id}' not found.")
            if task.status == "completed":
                raise ValueError("Cannot enqueue an already completed task.")
            done = self._completed_ids()
            blocking = self.dep_graph.get_blocking_prerequisites(task_id, done)
            if blocking:
                raise ValueError(
                    f"Task '{task_id}' is blocked by incomplete prerequisite(s): {', '.join(blocking)}."
                )
            ok = self.exec_queue.enqueue(task_id)
            self.save()
            return {"enqueued": ok, "queue": self.get_queue_view()}

    def dequeue_and_start(self) -> dict[str, Any]:
        """Dequeue the front task from the FIFO Execution Queue and mark it in_progress."""
        with self._lock:
            tid = self.exec_queue.dequeue()
            if tid is None:
                return {"ok": False, "message": "Execution queue is empty.", "queue": self.get_queue_view()}
            task = self.tasks.get(tid)
            if task is None or task.status == "completed":
                self.save()
                return {"ok": False, "message": f"Skipped stale item {tid}.", "queue": self.get_queue_view()}

            before = self._capture_full_task_state(tid)
            task.status = "in_progress"
            task.updated_at = utc_now_iso()
            self._recompute_heap_for()
            after = self._capture_full_task_state(tid)
            self._record_history(
                action="START",
                task_id=tid,
                task_title=task.title,
                summary=f"Dispatched '{task.title}' from execution queue",
                before_state=before,
                after_state=after,
            )
            self.save()
            return {
                "ok": True,
                "task": self._serialize_task_view(task),
                "message": f"Started {tid}: {task.title}",
                "queue": self.get_queue_view(),
            }

    def get_queue_view(self) -> dict[str, Any]:
        done = self._completed_ids()
        snap = self.exec_queue.to_snapshot(
            label_fn=lambda tid: self.tasks[tid].title if tid in self.tasks else tid
        )
        snap["detailed_items"] = [
            self._serialize_task_view(self.tasks[tid], done)
            for tid in self.exec_queue.to_list()
            if tid in self.tasks
        ]
        return snap

    # ------------------------------------------------------------------
    # Schedule Planner & Deadline Buckets
    # ------------------------------------------------------------------
    def get_execution_plan(self) -> dict[str, Any]:
        """Generate optimal topological schedule + deadline buckets + cumulative ETA."""
        with self._lock:
            self._recompute_heap_for()
            done = self._completed_ids()
            active_ids = {tid for tid, t in self.tasks.items() if t.status != "completed"}

            score_map = {
                tid: self._heap_priority(self.tasks[tid], done) for tid in active_ids
            }
            topo_order = self.dep_graph.topological_sort(
                subset=active_ids, score_fn=lambda nid: score_map[nid]
            )

            now = datetime.now(timezone.utc)
            cursor_time = now
            plan: list[dict[str, Any]] = []
            for step, tid in enumerate(topo_order, start=1):
                task = self.tasks[tid]
                view = self._serialize_task_view(task, done)
                start_iso = cursor_time.replace(microsecond=0).isoformat()
                cursor_time = cursor_time + timedelta(minutes=task.estimated_minutes)
                end_iso = cursor_time.replace(microsecond=0).isoformat()
                deadline_dt = parse_iso_datetime(task.deadline)
                view["step"] = step
                view["planned_start"] = start_iso
                view["planned_end"] = end_iso
                view["at_risk"] = cursor_time > deadline_dt
                plan.append(view)

            buckets: dict[str, list[dict[str, Any]]] = {
                "overdue": [],
                "today": [],
                "soon": [],
                "this_week": [],
                "later": [],
            }
            for item in plan:
                band = item["urgency_band"]
                key = "today" if band == "critical" else band
                buckets.setdefault(key, []).append(item)

            return {
                "plan": plan,
                "total_minutes": sum(p["estimated_minutes"] for p in plan),
                "at_risk_count": sum(1 for p in plan if p["at_risk"]),
                "deadline_buckets": buckets,
            }

    # ------------------------------------------------------------------
    # Telemetry & Data Structure Snapshots
    # ------------------------------------------------------------------
    def get_summary_stats(self) -> dict[str, Any]:
        with self._lock:
            self._recompute_heap_for()
            done = self._completed_ids()
            total = len(self.tasks)
            completed = len(done)
            in_progress = sum(1 for t in self.tasks.values() if t.status == "in_progress")
            todo = total - completed - in_progress
            ready = 0
            blocked = 0
            overdue = 0
            due_today = 0

            for tid, task in self.tasks.items():
                if task.status == "completed":
                    continue
                if self.dep_graph.is_ready(tid, done):
                    ready += 1
                else:
                    blocked += 1
                info = self._score_info(task, done)
                if info["urgency_band"] == "overdue":
                    overdue += 1
                elif info["urgency_band"] in ("critical", "today"):
                    due_today += 1

            next_best = self.peek_next_best()
            return {
                "total_tasks": total,
                "todo": todo,
                "in_progress": in_progress,
                "completed": completed,
                "ready": ready,
                "blocked": blocked,
                "overdue": overdue,
                "due_today": due_today,
                "queue_size": len(self.exec_queue),
                "heap_size": len(self.priority_heap),
                "hash_load_factor": self.tasks.load_factor,
                "hash_capacity": self.tasks.capacity,
                "trie_nodes": self.search_trie.node_count,
                "dag_edges": self.dep_graph.edge_count(),
                "can_undo": self.history.can_undo,
                "can_redo": self.history.can_redo,
                "undo_count": self.history.undo_count,
                "redo_count": self.history.redo_count,
                "next_best": next_best,
            }

    def get_ds_snapshot(self, trie_prefix: str = "") -> dict[str, Any]:
        with self._lock:
            self._recompute_heap_for()
            done = self._completed_ids()
            label_fn = lambda tid: self.tasks[tid].title if tid in self.tasks else tid
            active_ids = {tid for tid, t in self.tasks.items() if t.status != "completed"}
            score_map = {
                tid: self._heap_priority(self.tasks[tid], done) for tid in active_ids
            }

            return {
                "stats": self.get_summary_stats(),
                "min_heap": self.priority_heap.to_snapshot(label_fn=label_fn),
                "hash_map": self.tasks.to_snapshot(label_fn=lambda t: t.title),
                "history_dll": self.history.to_snapshot(),
                "circular_queue": self.get_queue_view(),
                "prefix_trie": self.search_trie.to_snapshot(prefix=trie_prefix, max_nodes=48),
                "dependency_dag": self.dep_graph.to_snapshot(
                    completed_ids=done,
                    label_fn=label_fn,
                    score_fn=lambda nid: score_map.get(nid, (0.0, "", nid)),
                ),
                "complexity_matrix": [
                    {
                        "structure": "Indexed Binary Min-Heap",
                        "purpose": "Dynamic urgency scheduling & reprioritization",
                        "key_ops": "peek O(1) · push/pop/update O(log n)",
                        "space": "O(n)",
                    },
                    {
                        "structure": "Chained Hash Map",
                        "purpose": "Instant task lookup, update & deletion by ID",
                        "key_ops": "get/set/delete O(1) avg",
                        "space": "O(n + buckets)",
                    },
                    {
                        "structure": "Doubly Linked List",
                        "purpose": "Linear mutation history & cursor Undo/Redo",
                        "key_ops": "record/undo/redo O(1)",
                        "space": "O(h) bounded",
                    },
                    {
                        "structure": "Circular Array Queue",
                        "purpose": "FIFO dispatch buffer for ready tasks",
                        "key_ops": "enqueue/dequeue/peek O(1)",
                        "space": "O(c) auto-resize",
                    },
                    {
                        "structure": "Prefix Trie",
                        "purpose": "Instant autocomplete & keyword search",
                        "key_ops": "insert O(w) · prefix O(m + k)",
                        "space": "O(Σ chars)",
                    },
                    {
                        "structure": "Directed Acyclic Graph",
                        "purpose": "Prerequisites, cycle check & topo schedule",
                        "key_ops": "cycle DFS O(V+E) · Kahn O((V+E) log V)",
                        "space": "O(V + E)",
                    },
                ],
            }

    # ------------------------------------------------------------------
    # Persistence & Seed Data
    # ------------------------------------------------------------------
    def save(self) -> None:
        if not self.storage_path:
            return
        with self._lock:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            edges: list[list[str]] = []
            for tid in sorted(self.tasks.keys()):
                for dep in self.dep_graph.get_dependents(tid):
                    edges.append([tid, dep])
            payload = {
                "next_seq": self._next_seq,
                "tasks": [t.to_dict() for t in self.tasks.values()],
                "dependencies": edges,
                "queue": self.exec_queue.to_list(),
                "history": {
                    "cursor_index": self.history._cursor_index,
                    "entries": [
                        {k: v for k, v in item.items() if k not in ("index", "is_cursor", "is_undone", "has_prev", "has_next")}
                        for item in self.history.to_list()
                    ],
                },
            }
            tmp = self.storage_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.storage_path)

    def load(self) -> None:
        if not self.storage_path or not self.storage_path.exists():
            return
        with self._lock:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            self._clear_all()
            self._next_seq = int(data.get("next_seq", 1))
            for raw_task in data.get("tasks", []):
                task = Task.from_dict(raw_task)
                self.tasks.set(task.id, task)
                self.search_trie.index_task(task.id, task.title, task.tags)
                self.dep_graph.add_node(task.id)
            for edge in data.get("dependencies", []):
                if len(edge) == 2 and edge[0] in self.tasks and edge[1] in self.tasks:
                    try:
                        self.dep_graph.add_dependency(edge[0], edge[1])
                    except CycleError:
                        pass
            self.exec_queue.load_list(
                [tid for tid in data.get("queue", []) if tid in self.tasks]
            )
            hist = data.get("history", {})
            self.history.load_state(
                hist.get("entries", []), int(hist.get("cursor_index", -1))
            )
            self._recompute_heap_for()

    def _clear_all(self) -> None:
        self.tasks.clear()
        self.priority_heap.clear()
        self.history.clear()
        self.exec_queue.clear()
        self.search_trie.clear()
        self.dep_graph.clear()
        self._next_seq = 1

    def seed_sample_data(self) -> None:
        """Populate realistic demo tasks showcasing every data structure."""
        with self._lock:
            self._clear_all()
            now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

            def rel_iso(hours: float) -> str:
                return (now + timedelta(hours=hours)).isoformat()

            t1 = self.create_task(
                title="Check pantry & write grocery list",
                description="List ingredients needed for breakfasts, lunches, and dinners this week.",
                category="Home",
                priority=2,
                deadline=rel_iso(-18),
                estimated_minutes=15,
                tags=["groceries", "kitchen", "planning"],
                status="completed",
                save=False,
            )
            t2 = self.create_task(
                title="Pay electricity & internet bills",
                description="Settle both monthly utility bills online before late fees kick in.",
                category="Finance",
                priority=1,
                deadline=rel_iso(-4),
                estimated_minutes=20,
                tags=["bills", "utilities", "urgent"],
                status="in_progress",
                save=False,
            )
            t3 = self.create_task(
                title="Buy groceries for the week",
                description="Pick up vegetables, milk, eggs, rice, fruit, and coffee.",
                category="Errands",
                priority=1,
                deadline=rel_iso(5),
                estimated_minutes=45,
                tags=["groceries", "shopping", "food"],
                prerequisites=[t1["id"]],
                save=False,
            )
            t4 = self.create_task(
                title="Schedule dentist checkup",
                description="Call the clinic to book a routine cleaning for next month.",
                category="Health",
                priority=2,
                deadline=rel_iso(14),
                estimated_minutes=10,
                tags=["dentist", "health", "appointment"],
                save=False,
            )
            t5 = self.create_task(
                title="Cook weekly meal prep",
                description="Prepare and portion lunches for Monday through Thursday.",
                category="Home",
                priority=2,
                deadline=rel_iso(20),
                estimated_minutes=60,
                tags=["cooking", "food", "kitchen"],
                prerequisites=[t3["id"]],
                save=False,
            )
            t6 = self.create_task(
                title="Go for a 30-minute evening walk",
                description="Take a brisk walk around the park after dinner and stretch.",
                category="Health",
                priority=3,
                deadline=rel_iso(32),
                estimated_minutes=35,
                tags=["exercise", "health", "outdoor"],
                save=False,
            )
            t7 = self.create_task(
                title="Wash, fold & put away laundry",
                description="Run darks and towels, fold dry clothes, and restock the closet.",
                category="Home",
                priority=3,
                deadline=rel_iso(48),
                estimated_minutes=50,
                tags=["laundry", "chores", "home"],
                save=False,
            )
            t8 = self.create_task(
                title="Clean kitchen & mop living room",
                description="Wipe counters, take out recycling, vacuum sofa, and mop floors.",
                category="Home",
                priority=4,
                deadline=rel_iso(96),
                estimated_minutes=45,
                tags=["cleaning", "chores", "home"],
                prerequisites=[t5["id"]],
                save=False,
            )
            t9 = self.create_task(
                title="Call parents to catch up",
                description="Check in on everyone and confirm plans for next weekend's dinner.",
                category="Social",
                priority=3,
                deadline=rel_iso(144),
                estimated_minutes=30,
                tags=["family", "call", "weekend"],
                save=False,
            )
            # Pre-seed the circular execution queue with two ready tasks
            self.exec_queue.enqueue(t2["id"])
            self.exec_queue.enqueue(t3["id"])
            self._recompute_heap_for()
            self.save()
