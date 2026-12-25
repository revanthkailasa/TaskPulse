"""Custom Hash Map with separate chaining and dynamic resizing.

Time Complexities (average / worst):
- get:    O(1) / O(n)
- set:    O(1) amortized / O(n)
- delete: O(1) / O(n)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Generic, Iterator, Optional, Tuple, TypeVar

K = TypeVar("K")
V = TypeVar("V")


@dataclass
class _Entry(Generic[K, V]):
    key: K
    value: V
    next: Optional[_Entry[K, V]] = None


class HashMap(Generic[K, V]):
    """Separate-chaining hash map with polynomial rolling hash and rehashing."""

    MAX_LOAD_FACTOR = 0.75
    MIN_CAPACITY = 8

    def __init__(self, initial_capacity: int = 16) -> None:
        capacity = max(self.MIN_CAPACITY, initial_capacity)
        # Round up to next power of 2 for fast bitmask indexing
        self._capacity = 1 << (capacity - 1).bit_length()
        self._buckets: list[Optional[_Entry[K, V]]] = [None] * self._capacity
        self._size = 0
        self._resize_count = 0

    def _hash(self, key: K) -> int:
        """FNV-1a style 32-bit hash for strings; fallback mixing for other keys."""
        if isinstance(key, str):
            h = 0x811C9DC5
            for ch in key:
                h ^= ord(ch)
                h = (h * 0x01000193) & 0xFFFFFFFF
            return h
        raw = hash(key) & 0xFFFFFFFF
        raw ^= raw >> 16
        return raw

    def _bucket_index(self, key: K) -> int:
        return self._hash(key) & (self._capacity - 1)

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def load_factor(self) -> float:
        return round(self._size / self._capacity, 3) if self._capacity else 0.0

    @property
    def resize_count(self) -> int:
        return self._resize_count

    def __len__(self) -> int:
        return self._size

    def __contains__(self, key: object) -> bool:
        try:
            idx = self._bucket_index(key)  # type: ignore[arg-type]
        except TypeError:
            return False
        node = self._buckets[idx]
        while node is not None:
            if node.key == key:
                return True
            node = node.next
        return False

    def __getitem__(self, key: K) -> V:
        idx = self._bucket_index(key)
        node = self._buckets[idx]
        while node is not None:
            if node.key == key:
                return node.value
            node = node.next
        raise KeyError(key)

    def __setitem__(self, key: K, value: V) -> None:
        self.set(key, value)

    def get(self, key: K, default: Optional[V] = None) -> Optional[V]:
        idx = self._bucket_index(key)
        node = self._buckets[idx]
        while node is not None:
            if node.key == key:
                return node.value
            node = node.next
        return default

    def set(self, key: K, value: V) -> None:
        if (self._size + 1) / self._capacity > self.MAX_LOAD_FACTOR:
            self._rehash(self._capacity * 2)

        idx = self._bucket_index(key)
        node = self._buckets[idx]
        while node is not None:
            if node.key == key:
                node.value = value
                return
            node = node.next

        new_entry = _Entry(key=key, value=value, next=self._buckets[idx])
        self._buckets[idx] = new_entry
        self._size += 1

    def delete(self, key: K) -> Optional[V]:
        idx = self._bucket_index(key)
        prev: Optional[_Entry[K, V]] = None
        node = self._buckets[idx]
        while node is not None:
            if node.key == key:
                if prev is None:
                    self._buckets[idx] = node.next
                else:
                    prev.next = node.next
                self._size -= 1
                return node.value
            prev = node
            node = node.next
        return None

    def clear(self) -> None:
        self._buckets = [None] * self._capacity
        self._size = 0

    def _rehash(self, new_capacity: int) -> None:
        old_buckets = self._buckets
        self._capacity = new_capacity
        self._buckets = [None] * new_capacity
        self._resize_count += 1
        for head in old_buckets:
            node = head
            while node is not None:
                next_node = node.next
                idx = self._bucket_index(node.key)
                node.next = self._buckets[idx]
                self._buckets[idx] = node
                node = next_node

    def items(self) -> Iterator[Tuple[K, V]]:
        for head in self._buckets:
            node = head
            while node is not None:
                yield (node.key, node.value)
                node = node.next

    def keys(self) -> Iterator[K]:
        for k, _ in self.items():
            yield k

    def values(self) -> Iterator[V]:
        for _, v in self.items():
            yield v

    def __iter__(self) -> Iterator[K]:
        return self.keys()

    def to_snapshot(self, label_fn: Optional[Any] = None) -> dict[str, Any]:
        """Return bucket layout and collision metrics for visualization."""
        buckets: list[dict[str, Any]] = []
        collisions = 0
        max_chain = 0
        occupied = 0

        for idx, head in enumerate(self._buckets):
            chain: list[dict[str, str]] = []
            node = head
            while node is not None:
                label = label_fn(node.value) if label_fn else str(node.key)
                chain.append({"key": str(node.key), "label": str(label)})
                node = node.next
            if chain:
                occupied += 1
                if len(chain) > 1:
                    collisions += len(chain) - 1
                if len(chain) > max_chain:
                    max_chain = len(chain)
            buckets.append({"index": idx, "chain": chain})

        return {
            "size": self._size,
            "capacity": self._capacity,
            "occupied_buckets": occupied,
            "collisions": collisions,
            "max_chain_length": max_chain,
            "load_factor": self.load_factor,
            "max_load_factor": self.MAX_LOAD_FACTOR,
            "resize_count": self._resize_count,
            "buckets": buckets,
        }
