from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

try:
    from .audit_engine import now_iso, rewrite_resume_from_audit, run_full_audit
except ImportError:  # Allows `python backend/main.py` during local debugging.
    from audit_engine import now_iso, rewrite_resume_from_audit, run_full_audit


BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"


class AuditRequest(BaseModel):
    githubUsername: Optional[str] = ""
    repositoryUrls: List[str] = Field(default_factory=list)
    liveUrls: List[str] = Field(default_factory=list)
    claimedLevel: Optional[str] = "not specified"
    targetRole: Optional[str] = "fullstack"
    yearsExperience: Optional[float] = 0
    location: Optional[str] = "remote"
    maxRepositories: Optional[int] = 50


class ResumeRewriteRequest(BaseModel):
    auditId: Optional[str] = None
    audit: Optional[Dict[str, Any]] = None


app = FastAPI(
    title="Developer Career Intelligence System",
    description="Evidence-based GitHub, live app, market-fit, roadmap, and resume audit API.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

AUDITS: Dict[str, Dict[str, Any]] = {}
AUDIT_LOCK = asyncio.Lock()


@app.get("/health")
async def health() -> Dict[str, str]:
    return {"status": "ok", "service": "developer-career-intelligence"}


@app.post("/audit")
async def start_audit(payload: AuditRequest, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    if not payload.githubUsername and not payload.repositoryUrls:
        raise HTTPException(status_code=400, detail="Provide a GitHub username or at least one repository URL.")

    audit_id = str(uuid.uuid4())
    job = {
        "id": audit_id,
        "status": "queued",
        "progress": 0,
        "message": "Queued",
        "createdAt": now_iso(),
        "result": None,
        "error": None,
    }
    async with AUDIT_LOCK:
        AUDITS[audit_id] = job

    payload_dict = payload.dict()
    payload_dict["auditId"] = audit_id
    payload_dict["createdAt"] = job["createdAt"]
    background_tasks.add_task(run_audit_job, audit_id, payload_dict)
    return job


@app.get("/audit/{audit_id}")
async def get_audit(audit_id: str) -> Dict[str, Any]:
    job = AUDITS.get(audit_id)
    if not job:
        raise HTTPException(status_code=404, detail="Audit not found.")
    return job


@app.post("/rewrite-resume")
async def rewrite_resume(payload: ResumeRewriteRequest) -> Dict[str, Any]:
    audit = payload.audit
    if payload.auditId:
        job = AUDITS.get(payload.auditId)
        if not job:
            raise HTTPException(status_code=404, detail="Audit not found.")
        if job["status"] != "complete" or not job.get("result"):
            raise HTTPException(status_code=409, detail="Audit is not complete yet.")
        audit = job["result"]
    if not audit:
        raise HTTPException(status_code=400, detail="Provide auditId or an audit result payload.")
    return rewrite_resume_from_audit(audit)


async def run_audit_job(audit_id: str, payload: Dict[str, Any]) -> None:
    async def progress(percent: int, message: str) -> None:
        async with AUDIT_LOCK:
            if audit_id in AUDITS:
                AUDITS[audit_id]["progress"] = percent
                AUDITS[audit_id]["message"] = message
                AUDITS[audit_id]["status"] = "running" if percent < 100 else AUDITS[audit_id]["status"]

    try:
        async with AUDIT_LOCK:
            AUDITS[audit_id]["status"] = "running"
            AUDITS[audit_id]["message"] = "Starting audit"
        result = await run_full_audit(payload, progress)
        async with AUDIT_LOCK:
            AUDITS[audit_id]["status"] = "complete"
            AUDITS[audit_id]["progress"] = 100
            AUDITS[audit_id]["message"] = "Audit complete"
            AUDITS[audit_id]["result"] = result
    except Exception as exc:
        async with AUDIT_LOCK:
            AUDITS[audit_id]["status"] = "failed"
            AUDITS[audit_id]["error"] = str(exc)
            AUDITS[audit_id]["message"] = "Audit failed"


@app.get("/")
async def root() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
