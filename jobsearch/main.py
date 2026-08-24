from __future__ import annotations

import base64
import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from jobsearch.analysis import analyze_with_ollama
from jobsearch.db import get_connection, init_db, now_iso, row_to_dict, rows_to_dicts
from jobsearch.interviews import evaluate_interview, generate_interview
from jobsearch.market import analyze_market_position, resume_evidence_summary
from jobsearch.ollama_client import OllamaClient
from jobsearch.relevance import DEFAULT_MIN_SCORE, assess_job_relevance
from jobsearch.resume_parser import extract_resume_text
from jobsearch.scraper import scrape_source


ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT_DIR / "static"

app = FastAPI(title="Local Job Search Command Center")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

_scheduler_stop = threading.Event()
_scheduler_thread: threading.Thread | None = None
_scheduler_last_run: str | None = None


class ResumeUpload(BaseModel):
    filename: str
    content_type: str = "application/octet-stream"
    content_base64: str


class SourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=8, max_length=2000)
    enabled: bool = True


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=8, max_length=2000)
    enabled: bool | None = None


class SettingsUpdate(BaseModel):
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    schedule_enabled: bool | None = None
    schedule_hour: int | None = Field(default=None, ge=0, le=23)
    schedule_minute: int | None = Field(default=None, ge=0, le=59)
    auto_analyze: bool | None = None


class ScrapeRunRequest(BaseModel):
    analyze: bool = False


class JobStatusUpdate(BaseModel):
    status: str


class InterviewStartRequest(BaseModel):
    question_count: int = Field(default=6, ge=3, le=10)


class InterviewAnswersUpdate(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)


class MarketReportRequest(BaseModel):
    context_note: str = Field(default="", max_length=2500)


def _json_list(value: str | None) -> list[str]:
    if not value:
        return []
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return []
    return payload if isinstance(payload, list) else []


def _json_dict(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _shape_job(row: dict[str, Any]) -> dict[str, Any]:
    shaped = dict(row)
    shaped["resume_tips"] = _json_list(shaped.get("resume_tips"))
    shaped["missing_keywords"] = _json_list(shaped.get("missing_keywords"))
    return shaped


def _shape_interview(row: dict[str, Any]) -> dict[str, Any]:
    shaped = dict(row)
    shaped["questions"] = _json_list(shaped.pop("questions_json", "[]"))
    shaped["answers"] = _json_dict(shaped.pop("answers_json", "{}"))
    shaped["feedback"] = _json_dict(shaped.pop("feedback_json", None))
    shaped["question_count"] = len(shaped["questions"])
    shaped["answer_count"] = len([answer for answer in shaped["answers"].values() if str(answer).strip()])
    return shaped


def _shape_market_report(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    shaped = dict(row)
    report = _json_dict(shaped.pop("report_json", None))
    summary = str(report.get("summary") or "")
    heuristic_prefix = "This is a heuristic market read because local Ollama did not return a full report. "
    if summary.startswith(heuristic_prefix):
        summary = summary.removeprefix(heuristic_prefix)
    if " Local model note:" in summary:
        summary = summary.split(" Local model note:", 1)[0].strip()
    if summary:
        report["summary"] = summary
    report.setdefault("current_market_identity", "")
    report.setdefault("experience_evidence", [])
    report.setdefault("best_fit_roles", [])
    report.setdefault("stretch_roles", [])
    report.setdefault("poor_fit_roles", [])
    report.setdefault("commodity_strength", "moderate")
    report.setdefault("commodity_read", "")
    return {**shaped, **report}


def _get_settings() -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM settings WHERE id = 1").fetchone()
    settings = row_to_dict(row) or {}
    settings["schedule_enabled"] = bool(settings.get("schedule_enabled"))
    settings["auto_analyze"] = bool(settings.get("auto_analyze"))
    return settings


def _get_latest_resume_text() -> str:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT extracted_text FROM resumes ORDER BY uploaded_at DESC, id DESC LIMIT 1"
        ).fetchone()
    return str(row["extracted_text"] or "") if row else ""


def _market_job_sample(limit: int = 28) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM jobs
            WHERE status NOT IN ('archived', 'filtered')
            ORDER BY COALESCE(fit_score, -1) DESC, last_seen_at DESC
            LIMIT ?
            """,
            (max(1, min(limit, 50)),),
        ).fetchall()
    return [_shape_job(row_to_dict(row) or {}) for row in rows]


def _save_market_report(context_note: str, report: dict[str, Any]) -> dict[str, Any]:
    timestamp = now_iso()
    stored_report = {key: value for key, value in report.items() if key != "market_json"}
    report_json = json.dumps(stored_report)
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO market_reports (
                context_note,
                report_json,
                market_status,
                market_error,
                created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                context_note,
                report_json,
                report.get("market_status", "analyzed"),
                report.get("market_error"),
                timestamp,
            ),
        )
        row = conn.execute(
            "SELECT * FROM market_reports WHERE id = ?",
            (int(cursor.lastrowid),),
        ).fetchone()
    return _shape_market_report(row_to_dict(row) or {}) or {}


def _get_job(job_id: int) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return row_to_dict(row) or {}


def _relevance_status(assessment: dict[str, Any]) -> str:
    return "filtered" if assessment.get("should_filter") else "new"


def _get_interview(interview_id: int) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM interviews WHERE id = ?", (interview_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Interview not found")
    return row_to_dict(row) or {}


def _latest_interview_for_job(job_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT * FROM interviews
            WHERE job_id = ?
            ORDER BY updated_at DESC, id DESC
            LIMIT 1
            """,
            (job_id,),
        ).fetchone()
    return row_to_dict(row) if row else None


def _upsert_job(
    source: dict[str, Any],
    job: dict[str, Any],
    resume_text: str | None = None,
) -> tuple[int, bool]:
    timestamp = now_iso()
    assessment = assess_job_relevance(
        resume_text if resume_text is not None else _get_latest_resume_text(),
        job,
        min_score=DEFAULT_MIN_SCORE,
    )
    incoming_status = _relevance_status(assessment)
    with get_connection() as conn:
        existing = conn.execute("SELECT id FROM jobs WHERE url = ?", (job["url"],)).fetchone()
        if existing:
            job_id = int(existing["id"])
            conn.execute(
                """
                UPDATE jobs
                SET source_id = ?,
                    source_name = ?,
                    title = ?,
                    company = ?,
                    location = ?,
                    description = CASE
                        WHEN ? != '' THEN ?
                        ELSE description
                    END,
                    scraped_at = ?,
                    last_seen_at = ?,
                    status = CASE
                        WHEN status IN ('new', 'filtered') THEN ?
                        ELSE status
                    END,
                    relevance_score = ?,
                    relevance_label = ?,
                    relevance_reason = ?,
                    relevance_json = ?
                WHERE id = ?
                """,
                (
                    source["id"],
                    source["name"],
                    job["title"],
                    job.get("company"),
                    job.get("location"),
                    job.get("description") or "",
                    job.get("description") or "",
                    timestamp,
                    timestamp,
                    incoming_status,
                    assessment["relevance_score"],
                    assessment["relevance_label"],
                    assessment["relevance_reason"],
                    assessment["relevance_json"],
                    job_id,
                ),
            )
            return job_id, False

        cursor = conn.execute(
            """
            INSERT INTO jobs (
                source_id,
                source_name,
                title,
                company,
                location,
                url,
                description,
                scraped_at,
                first_seen_at,
                last_seen_at,
                status,
                relevance_score,
                relevance_label,
                relevance_reason,
                relevance_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source["id"],
                source["name"],
                job["title"],
                job.get("company"),
                job.get("location"),
                job["url"],
                job.get("description"),
                timestamp,
                timestamp,
                timestamp,
                incoming_status,
                assessment["relevance_score"],
                assessment["relevance_label"],
                assessment["relevance_reason"],
                assessment["relevance_json"],
            ),
        )
        return int(cursor.lastrowid), True


def _save_analysis(job_id: int, analysis: dict[str, Any]) -> dict[str, Any]:
    timestamp = now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET fit_score = ?,
                callback_likelihood = ?,
                priority = ?,
                why_apply = ?,
                resume_tips = ?,
                missing_keywords = ?,
                positioning = ?,
                analysis_json = ?,
                analysis_status = ?,
                analysis_error = ?,
                analyzed_at = ?
            WHERE id = ?
            """,
            (
                analysis.get("fit_score"),
                analysis.get("callback_likelihood"),
                analysis.get("priority"),
                analysis.get("why_apply"),
                json.dumps(analysis.get("resume_tips") or []),
                json.dumps(analysis.get("missing_keywords") or []),
                analysis.get("positioning"),
                analysis.get("analysis_json") or json.dumps(analysis),
                analysis.get("analysis_status", "analyzed"),
                analysis.get("analysis_error"),
                timestamp,
                job_id,
            ),
        )
    return _shape_job(_get_job(job_id))


def _analyze_job(job_id: int) -> dict[str, Any]:
    resume_text = _get_latest_resume_text()
    settings = _get_settings()
    job = _get_job(job_id)
    analysis = analyze_with_ollama(
        resume_text=resume_text,
        job=job,
        base_url=str(settings["ollama_base_url"]),
        model=str(settings["ollama_model"]),
    )
    return _save_analysis(job_id, analysis)


def _run_scrape_cycle(analyze: bool = False) -> dict[str, Any]:
    with get_connection() as conn:
        sources = rows_to_dicts(
            conn.execute(
                "SELECT * FROM job_sources WHERE enabled = 1 ORDER BY created_at DESC"
            ).fetchall()
        )

    summary = {
        "sources": len(sources),
        "new_jobs": 0,
        "updated_jobs": 0,
        "filtered_jobs": 0,
        "analyzed_jobs": 0,
        "errors": [],
    }

    new_job_ids: list[int] = []
    resume_text = _get_latest_resume_text()
    for source in sources:
        result = scrape_source(source["name"], source["url"])
        with get_connection() as conn:
            conn.execute(
                "UPDATE job_sources SET last_scraped_at = ?, last_error = ? WHERE id = ?",
                (now_iso(), result.error, source["id"]),
            )

        if result.error:
            summary["errors"].append({"source": source["name"], "error": result.error})
            continue

        for job in result.jobs:
            job_id, created = _upsert_job(source, job, resume_text=resume_text)
            if created:
                stored_job = _get_job(job_id)
                if stored_job.get("status") == "filtered":
                    summary["filtered_jobs"] += 1
                else:
                    new_job_ids.append(job_id)
                    summary["new_jobs"] += 1
            else:
                summary["updated_jobs"] += 1

    if analyze:
        for job_id in new_job_ids[:25]:
            _analyze_job(job_id)
            summary["analyzed_jobs"] += 1

    return summary


def _scheduler_loop() -> None:
    global _scheduler_last_run
    while not _scheduler_stop.wait(45):
        settings = _get_settings()
        if not settings.get("schedule_enabled"):
            continue
        now = datetime.now()
        run_key = now.strftime("%Y-%m-%d")
        if _scheduler_last_run == run_key:
            continue
        current_minutes = now.hour * 60 + now.minute
        scheduled_minutes = int(settings["schedule_hour"]) * 60 + int(settings["schedule_minute"])
        if current_minutes >= scheduled_minutes:
            _run_scrape_cycle(analyze=bool(settings.get("auto_analyze")))
            _scheduler_last_run = run_key


@app.on_event("startup")
def startup() -> None:
    global _scheduler_thread
    init_db()
    _scheduler_stop.clear()
    _scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True)
    _scheduler_thread.start()


@app.on_event("shutdown")
def shutdown() -> None:
    _scheduler_stop.set()
    if _scheduler_thread and _scheduler_thread.is_alive():
        _scheduler_thread.join(timeout=2)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return _get_settings()


@app.put("/api/settings")
def update_settings(payload: SettingsUpdate) -> dict[str, Any]:
    current = _get_settings()
    updates = {
        "ollama_base_url": payload.ollama_base_url or current["ollama_base_url"],
        "ollama_model": payload.ollama_model or current["ollama_model"],
        "schedule_enabled": int(payload.schedule_enabled if payload.schedule_enabled is not None else current["schedule_enabled"]),
        "schedule_hour": payload.schedule_hour if payload.schedule_hour is not None else current["schedule_hour"],
        "schedule_minute": payload.schedule_minute if payload.schedule_minute is not None else current["schedule_minute"],
        "auto_analyze": int(payload.auto_analyze if payload.auto_analyze is not None else current["auto_analyze"]),
        "updated_at": now_iso(),
    }
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE settings
            SET ollama_base_url = ?,
                ollama_model = ?,
                schedule_enabled = ?,
                schedule_hour = ?,
                schedule_minute = ?,
                auto_analyze = ?,
                updated_at = ?
            WHERE id = 1
            """,
            (
                updates["ollama_base_url"],
                updates["ollama_model"],
                updates["schedule_enabled"],
                updates["schedule_hour"],
                updates["schedule_minute"],
                updates["auto_analyze"],
                updates["updated_at"],
            ),
        )
    return _get_settings()


@app.get("/api/ollama")
def ollama_status() -> dict[str, Any]:
    settings = _get_settings()
    health = OllamaClient(settings["ollama_base_url"]).health()
    health["configured_model"] = settings["ollama_model"]
    return health


@app.post("/api/resume")
def upload_resume(payload: ResumeUpload) -> dict[str, Any]:
    raw_content = payload.content_base64
    if "," in raw_content:
        raw_content = raw_content.split(",", 1)[1]
    try:
        data = base64.b64decode(raw_content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 file content") from exc

    parsed = extract_resume_text(payload.filename, payload.content_type, data)
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO resumes (
                filename,
                content_type,
                raw_bytes,
                extracted_text,
                parser_warnings,
                uploaded_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                payload.filename,
                payload.content_type,
                data,
                parsed["text"],
                parsed["warnings_json"],
                now_iso(),
            ),
        )
        resume_id = int(cursor.lastrowid)

    return {
        "id": resume_id,
        "filename": payload.filename,
        "content_type": payload.content_type,
        "uploaded_at": now_iso(),
        "text_length": len(parsed["text"]),
        "warnings": parsed["warnings"],
    }


@app.get("/api/resume/latest")
def latest_resume() -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, filename, content_type, length(extracted_text) AS text_length,
                   parser_warnings, uploaded_at
            FROM resumes
            ORDER BY uploaded_at DESC, id DESC
            LIMIT 1
            """
        ).fetchone()
    if row is None:
        return None
    resume = row_to_dict(row) or {}
    resume["warnings"] = _json_list(resume.pop("parser_warnings", "[]"))
    return resume


@app.get("/api/sources")
def list_sources() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM job_sources ORDER BY created_at DESC").fetchall()
    sources = rows_to_dicts(rows)
    for source in sources:
        source["enabled"] = bool(source["enabled"])
    return sources


@app.post("/api/sources")
def create_source(payload: SourceCreate) -> dict[str, Any]:
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO job_sources (name, url, enabled, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (payload.name.strip(), payload.url.strip(), int(payload.enabled), now_iso()),
        )
        source_id = int(cursor.lastrowid)
        row = conn.execute("SELECT * FROM job_sources WHERE id = ?", (source_id,)).fetchone()
    source = row_to_dict(row) or {}
    source["enabled"] = bool(source["enabled"])
    return source


@app.patch("/api/sources/{source_id}")
def update_source(source_id: int, payload: SourceUpdate) -> dict[str, Any]:
    with get_connection() as conn:
        existing = conn.execute("SELECT * FROM job_sources WHERE id = ?", (source_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Source not found")
        current = row_to_dict(existing) or {}
        conn.execute(
            """
            UPDATE job_sources
            SET name = ?, url = ?, enabled = ?
            WHERE id = ?
            """,
            (
                payload.name.strip() if payload.name is not None else current["name"],
                payload.url.strip() if payload.url is not None else current["url"],
                int(payload.enabled if payload.enabled is not None else current["enabled"]),
                source_id,
            ),
        )
        row = conn.execute("SELECT * FROM job_sources WHERE id = ?", (source_id,)).fetchone()
    source = row_to_dict(row) or {}
    source["enabled"] = bool(source["enabled"])
    return source


@app.delete("/api/sources/{source_id}")
def delete_source(source_id: int) -> dict[str, Any]:
    with get_connection() as conn:
        conn.execute("DELETE FROM job_sources WHERE id = ?", (source_id,))
    return {"ok": True}


@app.post("/api/scrape/run")
def run_scrape(payload: ScrapeRunRequest) -> dict[str, Any]:
    return _run_scrape_cycle(analyze=payload.analyze)


@app.get("/api/jobs")
def list_jobs(status: str | None = None, priority: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if not status or status == "all":
        clauses.append("status NOT IN ('archived', 'filtered')")
    elif status != "all":
        clauses.append("status = ?")
        params.append(status)
    if priority and priority != "all":
        clauses.append("priority = ?")
        params.append(priority)

    sql = "SELECT * FROM jobs"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY COALESCE(fit_score, -1) DESC, last_seen_at DESC LIMIT ?"
    params.append(max(1, min(limit, 500)))

    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_shape_job(row_to_dict(row) or {}) for row in rows]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: int) -> dict[str, Any]:
    return _shape_job(_get_job(job_id))


@app.post("/api/jobs/{job_id}/analyze")
def analyze_job(job_id: int) -> dict[str, Any]:
    return _analyze_job(job_id)


@app.post("/api/jobs/analyze-new")
def analyze_new(limit: int = 1) -> dict[str, Any]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id FROM jobs
            WHERE analysis_status IN ('pending', 'heuristic')
              AND status NOT IN ('archived', 'filtered')
            ORDER BY last_seen_at DESC
            LIMIT ?
            """,
            (max(1, min(limit, 10)),),
        ).fetchall()
    analyzed: list[dict[str, Any]] = []
    for row in rows:
        analyzed.append(_analyze_job(int(row["id"])))
    return {"count": len(analyzed), "jobs": analyzed}


@app.get("/api/market-report/latest")
def latest_market_report() -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM market_reports
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """
        ).fetchone()
    report = _shape_market_report(row_to_dict(row) or {}) if row else None
    if report is not None and not report.get("experience_evidence"):
        report["experience_evidence"] = resume_evidence_summary(_get_latest_resume_text())
    return report


@app.post("/api/market-report/generate")
def generate_market_report(payload: MarketReportRequest) -> dict[str, Any]:
    settings = _get_settings()
    report = analyze_market_position(
        resume_text=_get_latest_resume_text(),
        jobs=_market_job_sample(),
        context_note=payload.context_note.strip(),
        base_url=str(settings["ollama_base_url"]),
        model=str(settings["ollama_model"]),
    )
    return _save_market_report(payload.context_note.strip(), report)


@app.patch("/api/jobs/{job_id}/status")
def update_job_status(job_id: int, payload: JobStatusUpdate) -> dict[str, Any]:
    allowed = {"new", "reviewing", "tailor", "applied", "interviewing", "rejected", "archived", "filtered"}
    if payload.status not in allowed:
        raise HTTPException(status_code=400, detail="Unknown status")
    with get_connection() as conn:
        conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (payload.status, job_id))
    return _shape_job(_get_job(job_id))


@app.post("/api/jobs/refilter/run")
def refilter_jobs() -> dict[str, Any]:
    resume_text = _get_latest_resume_text()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM jobs
            WHERE status IN ('new', 'filtered')
            ORDER BY last_seen_at DESC
            """
        ).fetchall()

    summary = {
        "reviewed": 0,
        "kept": 0,
        "filtered": 0,
        "restored": 0,
        "threshold": DEFAULT_MIN_SCORE,
    }
    timestamp = now_iso()
    for row in rows:
        job = row_to_dict(row) or {}
        assessment = assess_job_relevance(resume_text, job, min_score=DEFAULT_MIN_SCORE)
        current_status = str(job.get("status") or "new")
        next_status = _relevance_status(assessment)
        if current_status == "filtered" and next_status == "new":
            summary["restored"] += 1
        elif current_status != "filtered" and next_status == "filtered":
            summary["filtered"] += 1
        else:
            summary["kept"] += 1
        summary["reviewed"] += 1
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?,
                    relevance_score = ?,
                    relevance_label = ?,
                    relevance_reason = ?,
                    relevance_json = ?,
                    last_seen_at = last_seen_at,
                    scraped_at = CASE WHEN scraped_at IS NULL THEN ? ELSE scraped_at END
                WHERE id = ?
                """,
                (
                    next_status,
                    assessment["relevance_score"],
                    assessment["relevance_label"],
                    assessment["relevance_reason"],
                    assessment["relevance_json"],
                    timestamp,
                    job["id"],
                ),
            )
    return summary


@app.get("/api/jobs/{job_id}/interviews/latest")
def latest_interview(job_id: int) -> dict[str, Any] | None:
    _get_job(job_id)
    interview = _latest_interview_for_job(job_id)
    return _shape_interview(interview) if interview else None


@app.post("/api/jobs/{job_id}/interviews/start")
def start_interview(job_id: int, payload: InterviewStartRequest) -> dict[str, Any]:
    job = _get_job(job_id)
    resume_text = _get_latest_resume_text()
    settings = _get_settings()
    generated = generate_interview(
        resume_text=resume_text,
        job=job,
        base_url=str(settings["ollama_base_url"]),
        model=str(settings["ollama_model"]),
        question_count=payload.question_count,
    )
    timestamp = now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO interviews (
                job_id,
                status,
                interviewer_brief,
                questions_json,
                answers_json,
                generation_status,
                generation_error,
                feedback_status,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                "in_progress",
                generated.get("interviewer_brief"),
                json.dumps(generated.get("questions") or []),
                "{}",
                generated.get("generation_status", "generated"),
                generated.get("generation_error"),
                "pending",
                timestamp,
                timestamp,
            ),
        )
        interview_id = int(cursor.lastrowid)
        conn.execute(
            "UPDATE jobs SET status = CASE WHEN status = 'new' THEN 'interviewing' ELSE status END WHERE id = ?",
            (job_id,),
        )
    return _shape_interview(_get_interview(interview_id))


@app.get("/api/interviews/{interview_id}")
def get_interview(interview_id: int) -> dict[str, Any]:
    return _shape_interview(_get_interview(interview_id))


@app.patch("/api/interviews/{interview_id}/answers")
def save_interview_answers(interview_id: int, payload: InterviewAnswersUpdate) -> dict[str, Any]:
    interview = _shape_interview(_get_interview(interview_id))
    answers = {
        **{str(key): str(value) for key, value in interview["answers"].items()},
        **{str(key): str(value) for key, value in payload.answers.items()},
    }
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE interviews
            SET answers_json = ?,
                updated_at = ?,
                feedback_status = CASE WHEN status = 'completed' THEN 'stale' ELSE feedback_status END
            WHERE id = ?
            """,
            (json.dumps(answers), now_iso(), interview_id),
        )
    return _shape_interview(_get_interview(interview_id))


@app.post("/api/interviews/{interview_id}/complete")
def complete_interview(interview_id: int, payload: InterviewAnswersUpdate) -> dict[str, Any]:
    interview = _shape_interview(_get_interview(interview_id))
    answers = {
        **{str(key): str(value) for key, value in interview["answers"].items()},
        **{str(key): str(value) for key, value in payload.answers.items()},
    }
    job = _get_job(int(interview["job_id"]))
    resume_text = _get_latest_resume_text()
    settings = _get_settings()
    feedback = evaluate_interview(
        resume_text=resume_text,
        job=job,
        questions=interview["questions"],
        answers=answers,
        base_url=str(settings["ollama_base_url"]),
        model=str(settings["ollama_model"]),
    )
    feedback_json = feedback.get("feedback_json") or json.dumps(feedback)
    timestamp = now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE interviews
            SET status = ?,
                answers_json = ?,
                feedback_json = ?,
                decision = ?,
                overall_score = ?,
                summary = ?,
                feedback_status = ?,
                feedback_error = ?,
                completed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                "completed",
                json.dumps(answers),
                feedback_json,
                feedback.get("decision"),
                feedback.get("overall_score"),
                feedback.get("summary"),
                feedback.get("feedback_status", "completed"),
                feedback.get("feedback_error"),
                timestamp,
                timestamp,
                interview_id,
            ),
        )
    return _shape_interview(_get_interview(interview_id))


@app.get("/api/metrics")
def metrics() -> dict[str, Any]:
    with get_connection() as conn:
        active_clause = "status NOT IN ('archived', 'filtered')"
        total = conn.execute(f"SELECT COUNT(*) AS count FROM jobs WHERE {active_clause}").fetchone()["count"]
        high = conn.execute(
            f"SELECT COUNT(*) AS count FROM jobs WHERE priority = 'high' AND {active_clause}"
        ).fetchone()["count"]
        applied = conn.execute("SELECT COUNT(*) AS count FROM jobs WHERE status = 'applied'").fetchone()["count"]
        avg_row = conn.execute(
            f"SELECT AVG(fit_score) AS avg_fit FROM jobs WHERE fit_score IS NOT NULL AND {active_clause}"
        ).fetchone()
        new_count = conn.execute("SELECT COUNT(*) AS count FROM jobs WHERE status = 'new'").fetchone()["count"]
        filtered_count = conn.execute("SELECT COUNT(*) AS count FROM jobs WHERE status = 'filtered'").fetchone()["count"]
    return {
        "total_jobs": total,
        "high_priority": high,
        "applied": applied,
        "new_jobs": new_count,
        "filtered_jobs": filtered_count,
        "average_fit": round(float(avg_row["avg_fit"] or 0)),
    }
