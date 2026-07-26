from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

_STATIC = Path(__file__).parent / "static"
WEB_HTML = (_STATIC / "index.html").read_text(encoding="utf-8")
DISCOVER_HTML = (_STATIC / "discover.html").read_text(encoding="utf-8")


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def home_page() -> str:
    return DISCOVER_HTML


@router.get("/discover", response_class=HTMLResponse, include_in_schema=False)
async def discover_page() -> str:
    return DISCOVER_HTML


@router.get("/parse", response_class=HTMLResponse, include_in_schema=False)
async def resolver_page() -> str:
    return WEB_HTML
