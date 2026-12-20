"""Shorts Studio API + static frontend.

    .venv/bin/uvicorn api.main:app --reload --port 8000
    open http://127.0.0.1:8000
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api.routes import router

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
FRONTEND_DIR = PROJECT_ROOT / "Frontend"

app = FastAPI(
    title="Shorts Studio",
    version="0.1.0",
    description="Fetch a YouTube transcript, draft a 9:16 Shorts script, validate and save it.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")

if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
