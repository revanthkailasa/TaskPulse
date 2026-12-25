"""Command-line interface for Smart Task Management and Priority Scheduler.

Examples:
    python cli.py list
    python cli.py next
    python cli.py plan
    python cli.py search "groceries"
    python cli.py add "Pick up dry cleaning" --priority 2 --hours 24 --tags errands,clothes
    python cli.py complete T-002
    python cli.py undo
    python cli.py stats
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.scheduler import SmartTaskScheduler

DATA_FILE = Path(__file__).resolve().parent / "data" / "tasks.json"


def _fmt_task(t: dict) -> str:
    state = "Done" if t["status"] == "completed" else ("Ready" if t["is_ready"] else "Waiting")
    return (
        f"{t['id']:<6} | Importance P{t['priority']} | {state:<7} | "
        f"{t['category']:<9} | {t['title']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Smart Task Scheduler CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List tasks in suggested order")
    p_list.add_argument("--status", default="all", choices=["all", "todo", "in_progress", "completed"])
    p_list.add_argument("--ready", action="store_true", help="Show only unblocked tasks")

    p_add = sub.add_parser("add", help="Add a new task")
    p_add.add_argument("title")
    p_add.add_argument("--priority", type=int, default=3, choices=[1, 2, 3, 4, 5])
    p_add.add_argument("--category", default="General")
    p_add.add_argument("--hours", type=float, default=24.0, help="Deadline hours from now")
    p_add.add_argument("--minutes", type=int, default=30, help="Estimated duration in minutes")
    p_add.add_argument("--tags", default="", help="Comma-separated tags")
    p_add.add_argument("--deps", default="", help="Comma-separated IDs of tasks to finish first")

    p_done = sub.add_parser("complete", help="Complete a task")
    p_done.add_argument("task_id")

    p_search = sub.add_parser("search", help="Search task titles and tags")
    p_search.add_argument("query")

    sub.add_parser("next", help="Show the next task to work on")
    sub.add_parser("plan", help="Show tasks in suggested order")
    sub.add_parser("history", help="Show recent changes")
    sub.add_parser("undo", help="Undo last operation")
    sub.add_parser("redo", help="Redo last undone operation")
    sub.add_parser("stats", help="Show task totals")

    args = parser.parse_args()
    sched = SmartTaskScheduler(storage_path=DATA_FILE, auto_seed=True)

    if args.command == "list":
        tasks = sched.list_tasks(status=args.status, ready_only=args.ready)
        if not tasks:
            print("No matching tasks.")
            return
        print(f"{'ID':<6} | IMPORTANCE | {'STATUS':<7} | {'CATEGORY':<9} | TITLE")
        print("-" * 80)
        for t in tasks:
            print(_fmt_task(t))

    elif args.command == "add":
        deadline = (datetime.now(timezone.utc) + timedelta(hours=args.hours)).replace(microsecond=0).isoformat()
        tags = [x.strip() for x in args.tags.split(",") if x.strip()]
        deps = [x.strip() for x in args.deps.split(",") if x.strip()]
        t = sched.create_task(
            title=args.title,
            priority=args.priority,
            category=args.category,
            deadline=deadline,
            estimated_minutes=args.minutes,
            tags=tags,
            prerequisites=deps,
        )
        print("Created:", _fmt_task(t))

    elif args.command == "complete":
        t = sched.complete_task(args.task_id)
        print("Completed:", _fmt_task(t))

    elif args.command == "search":
        res = sched.search_autocomplete(args.query)
        print(f"Matching words: {[s['term'] for s in res['suggestions']]}")
        for t in res["matches"]:
            print(_fmt_task(t))

    elif args.command == "next":
        nxt = sched.peek_next_best()
        print(_fmt_task(nxt) if nxt else "No ready tasks available.")

    elif args.command == "plan":
        plan = sched.get_execution_plan()
        print(f"Suggested task order ({plan['total_minutes']} min total, {plan['at_risk_count']} may be late):")
        for item in plan["plan"]:
            flag = " [MAY BE LATE]" if item["at_risk"] else ""
            print(f"  {item['step']:>2}. {item['id']} P{item['priority']} ({item['estimated_minutes']}m) — {item['title']}{flag}")

    elif args.command == "history":
        snap = sched.history.to_snapshot()
        print(f"Recent changes: {snap['size']} saved")
        for node in snap["nodes"]:
            marker = " <== CURRENT" if node["is_cursor"] else (" [undone]" if node["is_undone"] else "")
            print(f"  [{node['index']:>2}] {node['action']:<10} | {node['summary']}{marker}")

    elif args.command == "undo":
        print(sched.undo()["message"])

    elif args.command == "redo":
        print(sched.redo()["message"])

    elif args.command == "stats":
        s = sched.get_summary_stats()
        for k, v in s.items():
            if k != "next_best":
                print(f"{k:<18}: {v}")


if __name__ == "__main__":
    main()
