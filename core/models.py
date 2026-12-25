"""Task model and smart urgency scoring algorithm."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


VALID_STATUSES = ("todo", "in_progress", "completed")
VALID_CATEGORIES = ("Personal", "Work", "Errands", "Health", "Finance", "Home", "Social", "General")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso_datetime(value: str) -> datetime:
    """Parse an ISO-8601 date or datetime string into an aware UTC datetime."""
    raw = (value or "").strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_urgency_score(
    priority: int,
    deadline_iso: str,
    estimated_minutes: int,
    status: str = "todo",
    blocking_count: int = 0,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Compute a dynamic urgency score (LOWER = MORE URGENT, for Min-Heap).

    Factors:
    - Priority weight (1 = Critical -> 0 pts, 5 = Backlog -> 40 pts)
    - Deadline proximity:
        - Overdue: -35 to -15 pts (strong boost)
        - Due <= 6h: +2 pts
        - Due <= 24h: +8 pts
        - Due <= 72h: +18 pts
        - Due <= 168h (7d): +28 pts
        - Later: +35 to +50 pts
    - Quick-win bonus: shorter tasks get a tiny tie-break advantage
    - In-progress momentum bonus: -6 pts
    - Blocked penalty: +12 pts per unresolved prerequisite
    """
    ref = now or datetime.now(timezone.utc)
    deadline_dt = parse_iso_datetime(deadline_iso)
    hours_left = (deadline_dt - ref).total_seconds() / 3600.0

    prio = max(1, min(5, int(priority)))
    priority_pts = (prio - 1) * 10.0

    if hours_left < 0:
        overdue_hours = abs(hours_left)
        deadline_pts = max(-40.0, -18.0 - min(overdue_hours, 44.0) * 0.5)
        urgency_band = "overdue"
    elif hours_left <= 6:
        deadline_pts = 2.0 + (hours_left / 6.0) * 3.0
        urgency_band = "critical"
    elif hours_left <= 24:
        deadline_pts = 6.0 + ((hours_left - 6.0) / 18.0) * 8.0
        urgency_band = "today"
    elif hours_left <= 72:
        deadline_pts = 15.0 + ((hours_left - 24.0) / 48.0) * 10.0
        urgency_band = "soon"
    elif hours_left <= 168:
        deadline_pts = 26.0 + ((hours_left - 72.0) / 96.0) * 12.0
        urgency_band = "this_week"
    else:
        extra_days = min((hours_left - 168.0) / 24.0, 30.0)
        deadline_pts = 39.0 + extra_days * 0.5
        urgency_band = "later"

    duration_pts = min(max(estimated_minutes, 5), 480) / 120.0  # 0.04 .. 4.0
    status_pts = -6.0 if status == "in_progress" else 0.0
    blocked_pts = blocking_count * 12.0

    total = round(priority_pts + deadline_pts + duration_pts + status_pts + blocked_pts, 2)
    return {
        "score": total,
        "hours_left": round(hours_left, 1),
        "urgency_band": urgency_band,
        "breakdown": {
            "priority": round(priority_pts, 2),
            "deadline": round(deadline_pts, 2),
            "duration": round(duration_pts, 2),
            "momentum": round(status_pts, 2),
            "blocked_penalty": round(blocked_pts, 2),
        },
    }


@dataclass
class Task:
    id: str
    title: str
    description: str
    category: str
    priority: int  # 1 (Critical) to 5 (Low)
    deadline: str  # ISO-8601 UTC string
    estimated_minutes: int = 30
    status: str = "todo"  # todo | in_progress | completed
    tags: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    completed_at: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "priority": self.priority,
            "deadline": self.deadline,
            "estimated_minutes": self.estimated_minutes,
            "status": self.status,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        return cls(
            id=str(data["id"]),
            title=str(data["title"]).strip(),
            description=str(data.get("description", "")).strip(),
            category=str(data.get("category", "General")).strip() or "General",
            priority=max(1, min(5, int(data.get("priority", 3)))),
            deadline=parse_iso_datetime(str(data["deadline"])).isoformat(),
            estimated_minutes=max(5, int(data.get("estimated_minutes", 30))),
            status=data.get("status", "todo") if data.get("status") in VALID_STATUSES else "todo",
            tags=[str(t).strip().lower() for t in data.get("tags", []) if str(t).strip()],
            created_at=str(data.get("created_at") or utc_now_iso()),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
            completed_at=data.get("completed_at"),
        )
