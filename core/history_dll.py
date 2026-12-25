"""Doubly Linked List powering Task History and O(1) Undo / Redo.

The list maintains head, tail, and a cursor node pointing to the latest
applied state. Recording a new mutation truncates any redo tail beyond
the cursor so history remains strictly linear and consistent.

Time Complexities:
- record:    O(1) amortized (truncating k undone nodes is O(k))
- undo:      O(1)
- redo:      O(1)
- timeline:  O(n)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class HistoryEntry:
    entry_id: str
    action: str
    task_id: str
    task_title: str
    summary: str
    timestamp: str
    before_state: Optional[dict[str, Any]] = None
    after_state: Optional[dict[str, Any]] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "action": self.action,
            "task_id": self.task_id,
            "task_title": self.task_title,
            "summary": self.summary,
            "timestamp": self.timestamp,
            "before_state": self.before_state,
            "after_state": self.after_state,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HistoryEntry:
        return cls(
            entry_id=data["entry_id"],
            action=data["action"],
            task_id=data["task_id"],
            task_title=data["task_title"],
            summary=data["summary"],
            timestamp=data["timestamp"],
            before_state=data.get("before_state"),
            after_state=data.get("after_state"),
            metadata=data.get("metadata", {}),
        )


@dataclass
class _DLLNode:
    entry: HistoryEntry
    prev: Optional[_DLLNode] = None
    next: Optional[_DLLNode] = None


class HistoryDoublyLinkedList:
    """Doubly linked list with cursor-based undo/redo and capacity cap."""

    def __init__(self, max_entries: int = 100) -> None:
        self._head: Optional[_DLLNode] = None
        self._tail: Optional[_DLLNode] = None
        self._cursor: Optional[_DLLNode] = None
        self._size = 0
        self._cursor_index = -1
        self._max_entries = max(10, max_entries)

    def __len__(self) -> int:
        return self._size

    @property
    def can_undo(self) -> bool:
        return self._cursor is not None

    @property
    def can_redo(self) -> bool:
        if self._cursor is None:
            return self._head is not None
        return self._cursor.next is not None

    @property
    def undo_count(self) -> int:
        return self._cursor_index + 1

    @property
    def redo_count(self) -> int:
        return self._size - (self._cursor_index + 1)

    def record(self, entry: HistoryEntry) -> None:
        """Append a new history node after the cursor, discarding redo branch."""
        # Truncate redo branch
        if self._cursor is None:
            self._head = None
            self._tail = None
            self._size = 0
            self._cursor_index = -1
        elif self._cursor.next is not None:
            dropped = 0
            node = self._cursor.next
            while node is not None:
                dropped += 1
                node = node.next
            self._cursor.next = None
            self._tail = self._cursor
            self._size -= dropped

        new_node = _DLLNode(entry=entry, prev=self._tail, next=None)
        if self._head is None:
            self._head = new_node
            self._tail = new_node
        else:
            assert self._tail is not None
            self._tail.next = new_node
            self._tail = new_node

        self._cursor = new_node
        self._size += 1
        self._cursor_index += 1

        # Evict oldest head node if over capacity
        if self._size > self._max_entries and self._head is not None:
            self._head = self._head.next
            if self._head is not None:
                self._head.prev = None
            else:
                self._tail = None
            self._size -= 1
            self._cursor_index = max(-1, self._cursor_index - 1)

    def undo(self) -> Optional[HistoryEntry]:
        """Step cursor backward one node and return the entry to revert."""
        if self._cursor is None:
            return None
        entry = self._cursor.entry
        self._cursor = self._cursor.prev
        self._cursor_index -= 1
        return entry

    def redo(self) -> Optional[HistoryEntry]:
        """Step cursor forward one node and return the entry to re-apply."""
        target = self._head if self._cursor is None else self._cursor.next
        if target is None:
            return None
        self._cursor = target
        self._cursor_index += 1
        return target.entry

    def clear(self) -> None:
        self._head = None
        self._tail = None
        self._cursor = None
        self._size = 0
        self._cursor_index = -1

    def to_list(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        node = self._head
        idx = 0
        while node is not None:
            item = node.entry.to_dict()
            item["index"] = idx
            item["is_cursor"] = node is self._cursor
            item["is_undone"] = idx > self._cursor_index
            item["has_prev"] = node.prev is not None
            item["has_next"] = node.next is not None
            result.append(item)
            node = node.next
            idx += 1
        return result

    def load_state(self, entries: list[dict[str, Any]], cursor_index: int) -> None:
        self.clear()
        for raw in entries:
            self.record(HistoryEntry.from_dict(raw))
        target_idx = min(max(cursor_index, -1), self._size - 1)
        while self._cursor_index > target_idx:
            self.undo()

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "size": self._size,
            "max_entries": self._max_entries,
            "cursor_index": self._cursor_index,
            "can_undo": self.can_undo,
            "can_redo": self.can_redo,
            "undo_count": self.undo_count,
            "redo_count": self.redo_count,
            "head_id": self._head.entry.entry_id if self._head else None,
            "tail_id": self._tail.entry.entry_id if self._tail else None,
            "nodes": self.to_list(),
        }
