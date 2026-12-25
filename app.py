"""Zero-dependency HTTP REST API & static web server for Smart Task Scheduler.

Run with:
    python app.py [--host 127.0.0.1] [--port 8080]
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

from core.dependency_graph import CycleError
from core.scheduler import SmartTaskScheduler, TaskNotFoundError

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_FILE = BASE_DIR / "data" / "tasks.json"


def make_handler(scheduler: SmartTaskScheduler):
    """Create an HTTP handler class bound to a scheduler instance."""

    class SchedulerHandler(BaseHTTPRequestHandler):
        server_version = "SmartTaskScheduler/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep logs concise and readable
            print(f"[{self.log_date_time_string()}] {format % args}")

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, indent=None).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("JSON body must be an object.")
                return data
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid JSON payload: {exc}") from exc

        def _serve_static(self, rel_path: str) -> None:
            clean = unquote(rel_path).lstrip("/") or "index.html"
            target = (STATIC_DIR / clean).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(target))
            content = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith("text/") or mime == "application/javascript" else (mime or "application/octet-stream"))
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def _handle_api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
            def q(name: str, default: Optional[str] = None) -> Optional[str]:
                vals = query.get(name)
                return vals[0] if vals else default

            try:
                # ---- Health ----
                if method == "GET" and path == "/api/health":
                    self._send_json({"status": "ok", "service": "smart-task-scheduler"})
                    return

                # ---- Tasks collection ----
                if method == "GET" and path == "/api/tasks":
                    prio_raw = q("priority")
                    prio = int(prio_raw) if (prio_raw and prio_raw != "all") else None
                    tasks = scheduler.list_tasks(
                        status=q("status"),
                        category=q("category"),
                        priority=prio,
                        ready_only=(q("ready_only") == "true"),
                        query=q("q"),
                        sort_by=q("sort", "urgency") or "urgency",
                    )
                    self._send_json({"tasks": tasks, "stats": scheduler.get_summary_stats()})
                    return

                if method == "POST" and path == "/api/tasks":
                    body = self._read_json()
                    tags = body.get("tags", [])
                    if isinstance(tags, str):
                        tags = [t.strip() for t in tags.split(",") if t.strip()]
                    prereqs = body.get("prerequisites", [])
                    if isinstance(prereqs, str):
                        prereqs = [p.strip() for p in prereqs.split(",") if p.strip()]
                    created = scheduler.create_task(
                        title=body.get("title", ""),
                        description=body.get("description", ""),
                        category=body.get("category", "General"),
                        priority=int(body.get("priority", 3)),
                        deadline=body.get("deadline", ""),
                        estimated_minutes=int(body.get("estimated_minutes", 30)),
                        tags=tags,
                        prerequisites=prereqs,
                        status=body.get("status", "todo"),
                    )
                    self._send_json(
                        {"task": created, "stats": scheduler.get_summary_stats()},
                        status=HTTPStatus.CREATED,
                    )
                    return

                if method == "DELETE" and path == "/api/tasks":
                    deleted = [
                        scheduler.delete_task(task["id"])
                        for task in scheduler.list_tasks(sort_by="title")
                    ]
                    self._send_json(
                        {
                            "deleted": deleted,
                            "deleted_count": len(deleted),
                            "stats": scheduler.get_summary_stats(),
                        }
                    )
                    return

                # ---- Single task actions ----
                m_action = re.fullmatch(r"/api/tasks/([^/]+)/(complete|reopen|dependencies|enqueue)", path)
                if m_action:
                    task_id = unquote(m_action.group(1))
                    action = m_action.group(2)

                    if method == "POST" and action == "complete":
                        task = scheduler.complete_task(task_id)
                        self._send_json({"task": task, "stats": scheduler.get_summary_stats()})
                        return
                    if method == "POST" and action == "reopen":
                        task = scheduler.reopen_task(task_id)
                        self._send_json({"task": task, "stats": scheduler.get_summary_stats()})
                        return
                    if method == "POST" and action == "enqueue":
                        res = scheduler.enqueue_task(task_id)
                        self._send_json(res)
                        return
                    if action == "dependencies":
                        body = self._read_json()
                        prereq_id = str(body.get("prerequisite_id", "")).strip()
                        if not prereq_id:
                            raise ValueError("prerequisite_id is required.")
                        if method == "POST":
                            task = scheduler.add_dependency(prereq_id, task_id)
                            self._send_json({"task": task})
                            return
                        if method == "DELETE":
                            task = scheduler.remove_dependency(prereq_id, task_id)
                            self._send_json({"task": task})
                            return

                # ---- Single task CRUD ----
                m_task = re.fullmatch(r"/api/tasks/([^/]+)", path)
                if m_task:
                    task_id = unquote(m_task.group(1))
                    if method == "GET":
                        self._send_json({"task": scheduler.get_task(task_id)})
                        return
                    if method in ("PUT", "PATCH"):
                        body = self._read_json()
                        updated = scheduler.update_task(task_id, body)
                        self._send_json({"task": updated, "stats": scheduler.get_summary_stats()})
                        return
                    if method == "DELETE":
                        res = scheduler.delete_task(task_id)
                        self._send_json({**res, "stats": scheduler.get_summary_stats()})
                        return

                # ---- Trie Search & Autocomplete ----
                if method == "GET" and path == "/api/search":
                    prefix = q("q", "") or ""
                    self._send_json(scheduler.search_autocomplete(prefix))
                    return

                # ---- Undo / Redo / History ----
                if method == "GET" and path == "/api/history":
                    self._send_json({"history": scheduler.history.to_snapshot()})
                    return
                if method == "POST" and path == "/api/undo":
                    self._send_json(scheduler.undo())
                    return
                if method == "POST" and path == "/api/redo":
                    self._send_json(scheduler.redo())
                    return

                # ---- Execution Queue & Next Best ----
                if method == "GET" and path == "/api/queue":
                    self._send_json(scheduler.get_queue_view())
                    return
                if method == "GET" and path == "/api/queue/next-best":
                    self._send_json({"task": scheduler.peek_next_best()})
                    return
                if method == "POST" and path == "/api/queue/enqueue-ready":
                    body = self._read_json()
                    count = int(body.get("count", 3))
                    self._send_json(scheduler.enqueue_ready_tasks(count=count))
                    return
                if method == "POST" and path == "/api/queue/dequeue":
                    self._send_json(scheduler.dequeue_and_start())
                    return

                # ---- Schedule Plan & DAG ----
                if method == "GET" and path == "/api/schedule/plan":
                    self._send_json(scheduler.get_execution_plan())
                    return

                # ---- Data Structures Live Snapshot ----
                if method == "GET" and path == "/api/ds/snapshot":
                    trie_prefix = q("trie_prefix", "") or ""
                    self._send_json(scheduler.get_ds_snapshot(trie_prefix=trie_prefix))
                    return

                # ---- Reset Demo Seed Data ----
                if method == "POST" and path == "/api/seed/reset":
                    scheduler.seed_sample_data()
                    self._send_json({"ok": True, "stats": scheduler.get_summary_stats()})
                    return

                self._send_json({"error": f"Unknown API endpoint: {method} {path}"}, status=HTTPStatus.NOT_FOUND)
            except TaskNotFoundError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
            except CycleError as exc:
                self._send_json({"error": str(exc), "code": "CYCLE_ERROR"}, status=HTTPStatus.CONFLICT)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:  # pragma: no cover - defensive error guard
                self._send_json({"error": f"Internal error: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                self._handle_api("GET", parsed.path, parse_qs(parsed.query))
            else:
                self._serve_static(parsed.path)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                self._handle_api("POST", parsed.path, parse_qs(parsed.query))
            else:
                self._send_json({"error": "Method not allowed"}, status=HTTPStatus.METHOD_NOT_ALLOWED)

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            self._handle_api("PUT", parsed.path, parse_qs(parsed.query))

        def do_PATCH(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            self._handle_api("PATCH", parsed.path, parse_qs(parsed.query))

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            self._handle_api("DELETE", parsed.path, parse_qs(parsed.query))

    return SchedulerHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    storage_path: Optional[Path] = DATA_FILE,
    auto_seed: bool = True,
) -> tuple[ThreadingHTTPServer, SmartTaskScheduler]:
    scheduler = SmartTaskScheduler(storage_path=storage_path, auto_seed=auto_seed)
    server = ThreadingHTTPServer((host, port), make_handler(scheduler))
    return server, scheduler


def main() -> None:
    parser = argparse.ArgumentParser(description="Smart Task Management and Priority Scheduler")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default: 8080)")
    args = parser.parse_args()

    server, _ = create_server(host=args.host, port=args.port)
    print(f"Smart Task Scheduler running at http://{args.host}:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
