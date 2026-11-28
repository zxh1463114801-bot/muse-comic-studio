import json
import hashlib
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

from .settings import DATA


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path=None):
        self.path = path or DATA / "jobs.sqlite3"
        self.lock = threading.RLock()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, content TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, content TEXT NOT NULL)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def create(self, values: dict) -> dict:
        job: dict = dict(
            id=uuid.uuid4().hex[:16], status="queued", stage="等待处理", characters=[], scenes=[],
            panels=[], references=[], logs=[], error="", pause_requested=False, created_at=now(),
            updated_at=now(), exports=[], automanga_project_id=None,
            schema_version=2, pages=[], qc=None, documents=[], locations=[], props=[],
            work_profile="", style_bible=None, style_options=[], continuity=[], next_episode="",
        )
        job.update(values)
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            project_id = job.get("project_id")
            if project_id:
                row = db.execute("SELECT content FROM projects WHERE id=?", (project_id,)).fetchone()
                if not row:
                    raise ValueError("作品不存在，请重新选择作品")
                project = json.loads(row[0])
                if job.get("episode_number", 1) != project["next_episode_number"]:
                    raise ValueError("请使用该作品的下一话编号，避免重复或跳过连载进度")
                if any(not episode.get("script_ready") for episode in project["episodes"]):
                    raise ValueError("上一话文字稿尚未完成，请完成审核后再继续连载")
                digest = hashlib.sha256(job["novel"].strip().encode()).hexdigest()
                if any(episode.get("source_hash") == digest for episode in project["episodes"]):
                    raise ValueError("这份正文已在该作品中改编，请提供下一话的新正文")
                job.update(title=project["title"], style=project["style"])
                for field in ("characters", "style_bible", "style_options", "work_profile",
                              "locations", "props", "continuity", "next_episode"):
                    job[field] = project.get(field, job.get(field))
                job["previous_progress"] = list(project["episodes"])
                job["previous_continuity"] = list(project.get("continuity", []))
                # The visual medium and reading rules belong to the locked project style.
                job["medium"] = project.get("medium", job.get("medium", "color"))
                job["reading_direction"] = project.get("reading_direction", job.get("reading_direction", "ltr"))
            else:
                project_id = uuid.uuid4().hex[:16]
                project = {
                    "id": project_id, "title": job["title"], "style": job["style"],
                    "medium": job.get("medium", "color"), "reading_direction": job.get("reading_direction", "ltr"),
                    "style_bible": None, "style_options": [], "characters": [], "locations": [], "props": [],
                    "continuity": [], "work_profile": "", "episodes": [], "next_episode": "",
                    "next_episode_number": job.get("episode_number", 1), "created_at": now(), "updated_at": now(),
                }
                job["project_id"] = project_id
                job["previous_progress"] = []
                job["previous_continuity"] = []
            number = job.get("episode_number", 1)
            if any(episode["number"] == number for episode in project["episodes"]):
                raise ValueError("该作品的话数已存在")
            project["episodes"].append({
                "number": number, "job_id": job["id"], "script_ready": False,
                "source_hash": hashlib.sha256(job["novel"].strip().encode()).hexdigest(),
                "source_preview": job["novel"][:160],
            })
            project["next_episode_number"] = number + 1
            project["updated_at"] = now()
            db.execute("INSERT OR REPLACE INTO projects VALUES (?,?)",
                       (project_id, json.dumps(project, ensure_ascii=False)))
            db.execute("INSERT INTO jobs VALUES (?,?)", (job["id"], json.dumps(job, ensure_ascii=False)))
        return job

    def projects(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT content FROM projects ORDER BY rowid DESC").fetchall()
        return [json.loads(row[0]) for row in rows]

    def project(self, project_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT content FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            raise KeyError("作品不存在")
        return json.loads(row[0])

    def commit_episode(self, job_id: str):
        """Promote only reviewed production settings, never an unfinished plan."""
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT content FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise KeyError("任务不存在")
            job = json.loads(row[0])
            project_id = job.get("project_id")
            if not project_id:
                return  # Legacy jobs have no series.
            row = db.execute("SELECT content FROM projects WHERE id=?", (project_id,)).fetchone()
            if not row:
                return
            project = json.loads(row[0])
            ready = bool(job["scenes"]) and all(s.get("script_approved") for s in job["scenes"])
            ready = ready and not (job.get("qc") or {}).get("error_count")
            for episode in project["episodes"]:
                if episode["job_id"] == job_id:
                    episode.update(script_ready=ready, scene_count=len(job["scenes"]),
                                   page_count=len(job.get("pages", [])))
            # Existing later episodes keep the confirmed settings they were created from.
            if ready and project["episodes"][-1]["job_id"] == job_id:
                for field in ("characters", "style_bible", "style_options", "work_profile",
                              "locations", "props", "continuity", "next_episode"):
                    project[field] = job.get(field, project.get(field))
                project["style"] = job["style"]
            project["updated_at"] = now()
            db.execute("UPDATE projects SET content=? WHERE id=?",
                       (json.dumps(project, ensure_ascii=False), project_id))

    def get(self, job_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT content FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("任务不存在")
        return json.loads(row[0])

    def list(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT content FROM jobs ORDER BY rowid DESC").fetchall()
        jobs = [json.loads(row[0]) for row in rows]
        return [
            {k: v for k, v in job.items() if k not in (
                "novel", "scenes", "panels", "logs", "characters", "source_paragraphs",
                "locations", "props", "previous_progress", "style_options", "work_profile", "continuity",
            )}
            | {"panel_count": len(job["panels"])}
            for job in jobs
        ]

    def update(self, job_id: str, operation=None, **values) -> dict:
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT content FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise KeyError("任务不存在")
            job = json.loads(row[0])
            if operation:
                operation(job)
            job.update(values)
            job["updated_at"] = now()
            db.execute("UPDATE jobs SET content=? WHERE id=?", (json.dumps(job, ensure_ascii=False), job_id))
        return job

    def log(self, job_id: str, message: str, **values) -> dict:
        def append(job):
            job["logs"].append({"time": now(), "message": message})
            job["logs"] = job["logs"][-500:]
        return self.update(job_id, append, **values)

    def recover(self):
        for summary in self.list():
            job = self.get(summary["id"])
            if job["status"] in ("queued", "planning", "storyboarding", "reviewing", "generating"):
                def mark(current):
                    for panel in current["panels"]:
                        if panel["status"] == "generating":
                            panel["status"] = "needs_attention"
                    current["logs"].append({
                        "time": now(),
                        "message": "服务已重启，任务已保存。可能已提交的出图任务需核对后再重试。",
                    })
                self.update(job["id"], mark, status="paused", stage="服务重启后暂停")


store = Store()
