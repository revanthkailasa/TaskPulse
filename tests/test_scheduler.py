"""Comprehensive unit & integration tests for Smart Task Scheduler."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import DATA_FILE, create_server
from core.dependency_graph import CycleError, DependencyGraph
from core.hash_map import HashMap
from core.history_dll import HistoryDoublyLinkedList, HistoryEntry
from core.min_heap import IndexedMinHeap
from core.queue import CircularQueue
from core.scheduler import SmartTaskScheduler
from core.trie import PrefixTrie
from wsgi import _default_storage_path, create_wsgi_app


def future_iso(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).replace(microsecond=0).isoformat()


class TestDataStructures(unittest.TestCase):
    def test_hash_map_crud_and_rehash(self) -> None:
        hm: HashMap[str, int] = HashMap(initial_capacity=8)
        for i in range(40):
            hm.set(f"K-{i}", i)
        self.assertEqual(len(hm), 40)
        self.assertGreater(hm.capacity, 8)
        self.assertGreater(hm.resize_count, 0)
        self.assertEqual(hm.get("K-17"), 17)
        hm.set("K-17", 999)
        self.assertEqual(hm["K-17"], 999)
        self.assertEqual(hm.delete("K-17"), 999)
        self.assertNotIn("K-17", hm)
        self.assertEqual(len(hm), 39)

    def test_indexed_min_heap_operations(self) -> None:
        heap = IndexedMinHeap()
        heap.push("A", (10.0, "2026-01-01", "A"))
        heap.push("B", (5.0, "2026-01-01", "B"))
        heap.push("C", (20.0, "2026-01-01", "C"))
        self.assertEqual(heap.peek()[0], "B")  # type: ignore[index]

        # Decrease-key promotes C to root
        heap.update_key("C", (1.0, "2026-01-01", "C"))
        self.assertEqual(heap.peek()[0], "C")  # type: ignore[index]

        # Increase-key demotes C
        heap.update_key("C", (50.0, "2026-01-01", "C"))
        self.assertEqual(heap.peek()[0], "B")  # type: ignore[index]

        # Arbitrary removal
        heap.remove("A")
        self.assertNotIn("A", heap)
        self.assertEqual([k for k, _ in heap.sorted_items()], ["B", "C"])
        self.assertEqual(heap.pop()[0], "B")  # type: ignore[index]
        self.assertEqual(heap.pop()[0], "C")  # type: ignore[index]
        self.assertIsNone(heap.pop())

    def test_history_dll_undo_redo_truncation(self) -> None:
        dll = HistoryDoublyLinkedList(max_entries=10)

        def rec(n: int) -> None:
            dll.record(
                HistoryEntry(f"H{n}", "CREATE", f"T{n}", f"Task {n}", f"msg {n}", future_iso(0))
            )

        rec(1)
        rec(2)
        rec(3)
        self.assertEqual(dll.undo_count, 3)
        self.assertEqual(dll.undo().entry_id, "H3")  # type: ignore[union-attr]
        self.assertEqual(dll.undo().entry_id, "H2")  # type: ignore[union-attr]
        self.assertEqual(dll.redo_count, 2)
        self.assertEqual(dll.redo().entry_id, "H2")  # type: ignore[union-attr]

        # Recording a new node drops redo branch (H3)
        rec(4)
        self.assertFalse(dll.can_redo)
        self.assertEqual(dll.undo_count, 3)
        ids = [n["entry_id"] for n in dll.to_list()]
        self.assertEqual(ids, ["H1", "H2", "H4"])

    def test_circular_queue_wrap_and_resize(self) -> None:
        q = CircularQueue(capacity=4)
        self.assertTrue(q.enqueue("T1"))
        self.assertTrue(q.enqueue("T2"))
        self.assertFalse(q.enqueue("T2"))  # deduplicated
        self.assertTrue(q.enqueue("T3"))
        self.assertEqual(q.dequeue(), "T1")
        self.assertTrue(q.enqueue("T4"))
        self.assertTrue(q.enqueue("T5"))  # wraps around tail -> 0
        self.assertTrue(q.enqueue("T6"))  # triggers resize
        self.assertEqual(q.capacity, 8)
        self.assertEqual(q.to_list(), ["T2", "T3", "T4", "T5", "T6"])

    def test_prefix_trie_search_and_delete(self) -> None:
        trie = PrefixTrie()
        trie.index_task("T1", "Implement OAuth2 authentication", ["security", "api"])
        trie.index_task("T2", "Optimize API rate limiter", ["api", "redis"])
        self.assertEqual(trie.search_prefix("auth"), ["T1"])
        self.assertEqual(trie.search_prefix("api"), ["T1", "T2"])
        self.assertEqual(trie.search_prefix("api sec"), ["T1"])
        suggestions = [s["term"] for s in trie.autocomplete("au")]
        self.assertIn("authentication", suggestions)
        trie.remove_task("T1")
        self.assertEqual(trie.search_prefix("auth"), [])
        self.assertEqual(trie.search_prefix("api"), ["T2"])

    def test_dag_cycle_detection_and_topo_sort(self) -> None:
        g = DependencyGraph()
        g.add_dependency("A", "B")
        g.add_dependency("B", "C")
        with self.assertRaises(CycleError):
            g.add_dependency("C", "A")
        with self.assertRaises(CycleError):
            g.add_dependency("A", "A")
        order = g.topological_sort()
        self.assertEqual(order, ["A", "B", "C"])


class TestSchedulerIntegration(unittest.TestCase):
    def test_lifecycle_undo_redo_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            s = SmartTaskScheduler(storage_path=path)
            t1 = s.create_task("Write core", deadline=future_iso(10), priority=2, tags=["core"])
            t2 = s.create_task("Write tests", deadline=future_iso(20), priority=1, prerequisites=[t1["id"]])

            # t2 is blocked until t1 is complete
            self.assertEqual(s.peek_next_best()["id"], t1["id"])  # type: ignore[index]
            with self.assertRaises(ValueError):
                s.enqueue_task(t2["id"])

            # Cycle check via scheduler
            with self.assertRaises(CycleError):
                s.add_dependency(t2["id"], t1["id"])

            # Complete t1 -> unlocks t2
            s.complete_task(t1["id"])
            self.assertEqual(s.peek_next_best()["id"], t2["id"])  # type: ignore[index]

            # Undo completion -> t1 active again and t2 blocked again
            res = s.undo()
            self.assertTrue(res["ok"])
            self.assertEqual(s.peek_next_best()["id"], t1["id"])  # type: ignore[index]

            # Redo completion
            self.assertTrue(s.redo()["ok"])
            self.assertEqual(s.peek_next_best()["id"], t2["id"])  # type: ignore[index]

            # Persistence reload check
            s2 = SmartTaskScheduler(storage_path=path)
            self.assertEqual(len(s2.tasks), 2)
            self.assertEqual(s2.get_task(t1["id"])["status"], "completed")
            self.assertTrue(s2.get_task(t2["id"])["is_ready"])

    def test_http_api_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "api_tasks.json"
            server, _ = create_server(host="127.0.0.1", port=0, storage_path=path)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"

            def req(method: str, route: str, payload=None):
                data = json.dumps(payload).encode("utf-8") if payload is not None else None
                r = urllib.request.Request(
                    base + route,
                    data=data,
                    method=method,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(r, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            try:
                st, body = req("GET", "/api/health")
                self.assertEqual(st, 200)
                self.assertEqual(body["status"], "ok")

                st, body = req("GET", "/api/tasks")
                self.assertEqual(st, 200)
                self.assertEqual(body["tasks"], [])

                st, created = req(
                    "POST",
                    "/api/tasks",
                    {
                        "title": "API smoke task",
                        "priority": 1,
                        "category": "DSA",
                        "deadline": future_iso(6),
                        "estimated_minutes": 25,
                        "tags": ["smoke", "api"],
                    },
                )
                self.assertEqual(st, 201)
                tid = created["task"]["id"]

                st, search = req("GET", "/api/search?q=smok")
                self.assertEqual(st, 200)
                self.assertTrue(any(m["id"] == tid for m in search["matches"]))

                st, ds = req("GET", "/api/ds/snapshot")
                self.assertEqual(st, 200)
                for key in ("min_heap", "hash_map", "history_dll", "circular_queue", "prefix_trie", "dependency_dag"):
                    self.assertIn(key, ds)

                # Undo created task
                st, u = req("POST", "/api/undo", {})
                self.assertEqual(st, 200)
                self.assertTrue(u["ok"])

                # Verify 404 after undo
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    req("GET", f"/api/tasks/{tid}")
                self.assertEqual(ctx.exception.code, 404)

                # Verify HTML dashboard serves
                with urllib.request.urlopen(base + "/", timeout=5) as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn("TaskPulse", html)
                    self.assertNotIn("btnResetDemo", html)

                for index in range(2):
                    st, _ = req(
                        "POST",
                        "/api/tasks",
                        {"title": f"Bulk delete task {index}", "deadline": future_iso(6)},
                    )
                    self.assertEqual(st, 201)
                st, deleted = req("DELETE", "/api/tasks")
                self.assertEqual(st, 200)
                self.assertEqual(deleted["deleted_count"], 2)
                self.assertEqual(deleted["stats"]["total_tasks"], 0)

                st, empty = req("GET", "/api/tasks")
                self.assertEqual(st, 200)
                self.assertEqual(empty["tasks"], [])

                st, undo = req("POST", "/api/undo", {})
                self.assertEqual(st, 200)
                self.assertTrue(undo["ok"])
                self.assertEqual(len(req("GET", "/api/tasks")[1]["tasks"]), 1)
            finally:
                server.shutdown()
                server.server_close()


class TestWSGIIntegration(unittest.TestCase):
    def test_vercel_uses_ephemeral_in_memory_storage(self) -> None:
        with patch.dict("os.environ", {"VERCEL": "1"}):
            self.assertIsNone(_default_storage_path())

        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(_default_storage_path(), DATA_FILE)

    def test_dashboard_api_and_saved_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            application = create_wsgi_app(storage_path=path)

            def request(method: str, path_info: str, payload=None):
                body = json.dumps(payload).encode("utf-8") if payload is not None else b""
                environ = {
                    "REQUEST_METHOD": method,
                    "PATH_INFO": path_info,
                    "QUERY_STRING": "",
                    "CONTENT_LENGTH": str(len(body)),
                    "CONTENT_TYPE": "application/json",
                    "wsgi.input": io.BytesIO(body),
                }
                response = {}

                def start_response(status, headers):
                    response["status"] = status
                    response["headers"] = headers

                response_body = b"".join(application(environ, start_response))
                return response, response_body

            response, page = request("GET", "/")
            self.assertTrue(response["status"].startswith("200 "))
            self.assertIn(b"TaskPulse", page)

            response, health = request("GET", "/api/health")
            self.assertTrue(response["status"].startswith("200 "))
            self.assertEqual(json.loads(health)["status"], "ok")

            response, _ = request("POST", "/api/tasks", {
                "title": "WSGI smoke task",
                "deadline": future_iso(10),
            })
            self.assertTrue(response["status"].startswith("201 "))
            self.assertTrue(path.is_file())
            self.assertEqual(len(SmartTaskScheduler(storage_path=path).tasks), 1)

    def test_static_paths_cannot_escape_static_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            application = create_wsgi_app(storage_path=Path(tmp) / "tasks.json")
            environ = {
                "REQUEST_METHOD": "GET",
                "PATH_INFO": "/%2e%2e/app.py",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": "0",
                "wsgi.input": io.BytesIO(),
            }
            response = {}

            def start_response(status, headers):
                response["status"] = status

            body = b"".join(application(environ, start_response))
            self.assertTrue(response["status"].startswith("404 "))
            self.assertNotIn(b"ThreadingHTTPServer", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
