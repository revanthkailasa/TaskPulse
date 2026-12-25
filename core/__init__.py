"""Smart Task Management and Priority Scheduler - Core data structures."""

from .hash_map import HashMap
from .history_dll import HistoryDoublyLinkedList, HistoryEntry
from .min_heap import IndexedMinHeap
from .queue import CircularQueue
from .trie import PrefixTrie
from .dependency_graph import DependencyGraph, CycleError
from .models import Task, compute_urgency_score
from .scheduler import SmartTaskScheduler

__all__ = [
    "HashMap",
    "HistoryDoublyLinkedList",
    "HistoryEntry",
    "IndexedMinHeap",
    "CircularQueue",
    "PrefixTrie",
    "DependencyGraph",
    "CycleError",
    "Task",
    "compute_urgency_score",
    "SmartTaskScheduler",
]
