"""Dynamically resizing Circular Array Queue (FIFO) for task execution.

Time Complexities:
- enqueue: O(1) amortized
- dequeue: O(1)
- peek:    O(1)
- remove:  O(n)
"""

from __future__ import annotations

from typing import Any, Optional


class CircularQueue:
    """FIFO ring buffer storing queued task IDs ready for execution."""

    def __init__(self, capacity: int = 8) -> None:
        self._capacity = max(4, capacity)
        self._buffer: list[Optional[str]] = [None] * self._capacity
        self._head = 0
        self._tail = 0
        self._size = 0

    def __len__(self) -> int:
        return self._size

    def __contains__(self, item: str) -> bool:
        for i in range(self._size):
            if self._buffer[(self._head + i) % self._capacity] == item:
                return True
        return False

    @property
    def capacity(self) -> int:
        return self._capacity

    def is_empty(self) -> bool:
        return self._size == 0

    def is_full(self) -> bool:
        return self._size == self._capacity

    def enqueue(self, item: str) -> bool:
        """Append item if not already queued; auto-resizes when full."""
        if item in self:
            return False
        if self.is_full():
            self._resize(self._capacity * 2)
        self._buffer[self._tail] = item
        self._tail = (self._tail + 1) % self._capacity
        self._size += 1
        return True

    def dequeue(self) -> Optional[str]:
        if self._size == 0:
            return None
        item = self._buffer[self._head]
        self._buffer[self._head] = None
        self._head = (self._head + 1) % self._capacity
        self._size -= 1
        return item

    def peek(self) -> Optional[str]:
        if self._size == 0:
            return None
        return self._buffer[self._head]

    def remove(self, item: str) -> bool:
        """Remove a specific task ID while preserving FIFO order."""
        items = self.to_list()
        if item not in items:
            return False
        items.remove(item)
        self._buffer = [None] * self._capacity
        self._head = 0
        self._tail = 0
        self._size = 0
        for val in items:
            self.enqueue(val)
        return True

    def clear(self) -> None:
        self._buffer = [None] * self._capacity
        self._head = 0
        self._tail = 0
        self._size = 0

    def _resize(self, new_capacity: int) -> None:
        new_buf: list[Optional[str]] = [None] * new_capacity
        for i in range(self._size):
            new_buf[i] = self._buffer[(self._head + i) % self._capacity]
        self._buffer = new_buf
        self._capacity = new_capacity
        self._head = 0
        self._tail = self._size

    def to_list(self) -> list[str]:
        out: list[str] = []
        for i in range(self._size):
            val = self._buffer[(self._head + i) % self._capacity]
            if val is not None:
                out.append(val)
        return out

    def load_list(self, items: list[str]) -> None:
        self.clear()
        for item in items:
            self.enqueue(item)

    def to_snapshot(self, label_fn: Optional[Any] = None) -> dict[str, Any]:
        slots: list[dict[str, Any]] = []
        for idx, val in enumerate(self._buffer):
            slots.append(
                {
                    "index": idx,
                    "key": val,
                    "label": label_fn(val) if (val and label_fn) else val,
                    "is_head": self._size > 0 and idx == self._head,
                    "is_tail": idx == self._tail,
                }
            )
        return {
            "size": self._size,
            "capacity": self._capacity,
            "head": self._head,
            "tail": self._tail,
            "items": self.to_list(),
            "slots": slots,
        }
