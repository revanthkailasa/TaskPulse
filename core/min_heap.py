"""Indexed Binary Min-Heap (Priority Queue) implemented from scratch.

Supports O(log n) arbitrary key updates and removals via an auxiliary index map.
Lower priority tuple sorts higher (popped first).

Time Complexities:
- peek:       O(1)
- push:       O(log n)
- pop:        O(log n)
- update_key: O(log n)
- remove:     O(log n)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Tuple


HeapPriority = Tuple[float, str, str]  # (urgency_score, deadline_iso, task_id)


@dataclass
class _HeapNode:
    key: str
    priority: HeapPriority


class IndexedMinHeap:
    """Binary min-heap with O(1) position lookup for decrease/increase-key."""

    def __init__(self) -> None:
        self._heap: list[_HeapNode] = []
        self._index: dict[str, int] = {}

    def __len__(self) -> int:
        return len(self._heap)

    def __contains__(self, key: str) -> bool:
        return key in self._index

    def is_empty(self) -> bool:
        return len(self._heap) == 0

    def peek(self) -> Optional[Tuple[str, HeapPriority]]:
        if not self._heap:
            return None
        top = self._heap[0]
        return (top.key, top.priority)

    def get_priority(self, key: str) -> Optional[HeapPriority]:
        idx = self._index.get(key)
        if idx is None:
            return None
        return self._heap[idx].priority

    def push(self, key: str, priority: HeapPriority) -> None:
        if key in self._index:
            self.update_key(key, priority)
            return
        node = _HeapNode(key=key, priority=priority)
        idx = len(self._heap)
        self._heap.append(node)
        self._index[key] = idx
        self._sift_up(idx)

    def pop(self) -> Optional[Tuple[str, HeapPriority]]:
        if not self._heap:
            return None
        root = self._heap[0]
        last = self._heap.pop()
        del self._index[root.key]

        if self._heap:
            self._heap[0] = last
            self._index[last.key] = 0
            self._sift_down(0)
        return (root.key, root.priority)

    def update_key(self, key: str, new_priority: HeapPriority) -> None:
        idx = self._index.get(key)
        if idx is None:
            self.push(key, new_priority)
            return
        old_priority = self._heap[idx].priority
        self._heap[idx].priority = new_priority
        if new_priority < old_priority:
            self._sift_up(idx)
        elif new_priority > old_priority:
            self._sift_down(idx)

    def remove(self, key: str) -> Optional[Tuple[str, HeapPriority]]:
        idx = self._index.get(key)
        if idx is None:
            return None
        removed = self._heap[idx]
        last = self._heap.pop()
        del self._index[key]

        if idx < len(self._heap):
            self._heap[idx] = last
            self._index[last.key] = idx
            parent = (idx - 1) // 2
            if idx > 0 and self._heap[idx].priority < self._heap[parent].priority:
                self._sift_up(idx)
            else:
                self._sift_down(idx)
        return (removed.key, removed.priority)

    def clear(self) -> None:
        self._heap.clear()
        self._index.clear()

    def sorted_items(self) -> list[Tuple[str, HeapPriority]]:
        """Return items in ascending priority order without mutating the heap."""
        copy = IndexedMinHeap()
        copy._heap = [_HeapNode(n.key, n.priority) for n in self._heap]
        copy._index = dict(self._index)
        result: list[Tuple[str, HeapPriority]] = []
        while not copy.is_empty():
            item = copy.pop()
            if item is not None:
                result.append(item)
        return result

    def _swap(self, i: int, j: int) -> None:
        self._heap[i], self._heap[j] = self._heap[j], self._heap[i]
        self._index[self._heap[i].key] = i
        self._index[self._heap[j].key] = j

    def _sift_up(self, idx: int) -> None:
        while idx > 0:
            parent = (idx - 1) // 2
            if self._heap[idx].priority < self._heap[parent].priority:
                self._swap(idx, parent)
                idx = parent
            else:
                break

    def _sift_down(self, idx: int) -> None:
        n = len(self._heap)
        while True:
            left = 2 * idx + 1
            right = 2 * idx + 2
            smallest = idx

            if left < n and self._heap[left].priority < self._heap[smallest].priority:
                smallest = left
            if right < n and self._heap[right].priority < self._heap[smallest].priority:
                smallest = right

            if smallest != idx:
                self._swap(idx, smallest)
                idx = smallest
            else:
                break

    def to_snapshot(self, label_fn: Optional[Any] = None) -> dict[str, Any]:
        nodes: list[dict[str, Any]] = []
        for idx, node in enumerate(self._heap):
            left = 2 * idx + 1
            right = 2 * idx + 2
            parent = (idx - 1) // 2 if idx > 0 else None
            nodes.append(
                {
                    "index": idx,
                    "key": node.key,
                    "label": label_fn(node.key) if label_fn else node.key,
                    "score": round(node.priority[0], 2),
                    "deadline": node.priority[1],
                    "parent": parent,
                    "left": left if left < len(self._heap) else None,
                    "right": right if right < len(self._heap) else None,
                }
            )
        return {
            "size": len(self._heap),
            "height": len(self._heap).bit_length() if self._heap else 0,
            "nodes": nodes,
        }
