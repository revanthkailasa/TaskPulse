"""Prefix Trie for fast autocomplete and prefix search over task titles/tags.

Indexes every normalized word prefix of a task's title and tags so typing
partial terms returns matching task IDs in O(m + k) where m is prefix length
and k is the number of matches in the subtrie.

Time Complexities:
- insert:        O(w) per word of length w
- delete:        O(w) per word
- search_prefix: O(m + k)
"""

from __future__ import annotations

import re
from typing import Any, Optional


_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


class _TrieNode:
    __slots__ = ("children", "task_ids", "is_end")

    def __init__(self) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.task_ids: set[str] = set()
        self.is_end: bool = False


class PrefixTrie:
    """Case-insensitive word-level Trie mapping prefixes to sets of task IDs."""

    def __init__(self) -> None:
        self._root = _TrieNode()
        self._task_tokens: dict[str, set[str]] = {}
        self._node_count = 1

    @property
    def node_count(self) -> int:
        return self._node_count

    @property
    def term_count(self) -> int:
        return len(self._collect_all_terms())

    def index_task(self, task_id: str, title: str, tags: Optional[list[str]] = None) -> None:
        """Remove any old tokens for task_id and insert fresh tokens."""
        self.remove_task(task_id)
        tokens: set[str] = set(tokenize(title))
        if tags:
            for tag in tags:
                tokens.update(tokenize(tag))
        # Also store full normalized title phrase for exact prefix feel
        clean_title = " ".join(tokenize(title))
        if clean_title:
            tokens.add(clean_title)

        for token in tokens:
            self._insert_token(token, task_id)
        self._task_tokens[task_id] = tokens

    def remove_task(self, task_id: str) -> None:
        tokens = self._task_tokens.pop(task_id, None)
        if not tokens:
            return
        for token in tokens:
            self._delete_token(token, task_id)

    def clear(self) -> None:
        self._root = _TrieNode()
        self._task_tokens.clear()
        self._node_count = 1

    def _insert_token(self, token: str, task_id: str) -> None:
        node = self._root
        for ch in token:
            child = node.children.get(ch)
            if child is None:
                child = _TrieNode()
                node.children[ch] = child
                self._node_count += 1
            node = child
        node.is_end = True
        node.task_ids.add(task_id)

    def _delete_token(self, token: str, task_id: str) -> None:
        path: list[tuple[_TrieNode, str]] = []
        node = self._root
        for ch in token:
            child = node.children.get(ch)
            if child is None:
                return
            path.append((node, ch))
            node = child
        node.task_ids.discard(task_id)
        if not node.task_ids:
            node.is_end = False
        # Prune empty leaf branches bottom-up
        while path:
            parent, ch = path.pop()
            child = parent.children[ch]
            if not child.children and not child.is_end and not child.task_ids:
                del parent.children[ch]
                self._node_count -= 1
            else:
                break

    def _find_node(self, prefix: str) -> Optional[_TrieNode]:
        node = self._root
        for ch in prefix:
            child = node.children.get(ch)
            if child is None:
                return None
            node = child
        return node

    def search_prefix(self, query: str) -> list[str]:
        """Return matching task IDs for a query string (multi-word AND semantics)."""
        terms = tokenize(query)
        if not terms:
            return []

        result_set: Optional[set[str]] = None
        for term in terms:
            node = self._find_node(term)
            if node is None:
                return []
            matches: set[str] = set()
            self._collect_ids(node, matches)
            if result_set is None:
                result_set = matches
            else:
                result_set &= matches
            if not result_set:
                return []
        return sorted(result_set or set())

    def autocomplete(self, prefix: str, limit: int = 8) -> list[dict[str, Any]]:
        """Return suggested terms starting with prefix along with match counts."""
        norm = " ".join(tokenize(prefix))
        if not norm:
            return []
        node = self._find_node(norm)
        if node is None:
            return []
        suggestions: list[dict[str, Any]] = []
        self._collect_terms(node, norm, suggestions, limit)
        suggestions.sort(key=lambda s: (-s["count"], len(s["term"]), s["term"]))
        return suggestions[:limit]

    def _collect_ids(self, node: _TrieNode, out: set[str]) -> None:
        if node.task_ids:
            out.update(node.task_ids)
        for child in node.children.values():
            self._collect_ids(child, out)

    def _collect_terms(
        self, node: _TrieNode, prefix: str, out: list[dict[str, Any]], limit: int
    ) -> None:
        if len(out) >= limit * 4:
            return
        if node.is_end and node.task_ids:
            out.append(
                {
                    "term": prefix,
                    "count": len(node.task_ids),
                    "task_ids": sorted(node.task_ids),
                }
            )
        for ch in sorted(node.children.keys()):
            self._collect_terms(node.children[ch], prefix + ch, out, limit)

    def _collect_all_terms(self) -> list[str]:
        terms: list[str] = []

        def dfs(node: _TrieNode, path: str) -> None:
            if node.is_end and node.task_ids:
                terms.append(path)
            for ch in sorted(node.children.keys()):
                dfs(node.children[ch], path + ch)

        dfs(self._root, "")
        return terms

    def to_snapshot(self, prefix: str = "", max_nodes: int = 45) -> dict[str, Any]:
        """Build a bounded tree snapshot suitable for interactive UI rendering."""
        norm = " ".join(tokenize(prefix))
        start = self._find_node(norm) if norm else self._root
        visited = 0

        def serialize(node: _TrieNode, ch: str, path: str, depth: int) -> dict[str, Any]:
            nonlocal visited
            visited += 1
            children: list[dict[str, Any]] = []
            if depth < 4 and visited < max_nodes:
                for next_ch in sorted(node.children.keys()):
                    if visited >= max_nodes:
                        break
                    children.append(
                        serialize(node.children[next_ch], next_ch, path + next_ch, depth + 1)
                    )
            return {
                "char": ch,
                "path": path,
                "is_end": node.is_end,
                "task_count": len(node.task_ids),
                "children": children,
            }

        tree = serialize(start, norm or "root", norm, 0) if start else None
        return {
            "total_nodes": self._node_count,
            "indexed_tasks": len(self._task_tokens),
            "prefix": norm,
            "tree": tree,
            "truncated": visited >= max_nodes,
        }
