from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, status

from src.plan_draft_store import PlanDraftStore
from src.agent_run_store import AgentRunStore


def get_plan_draft_store(request: Request) -> PlanDraftStore:
    store = getattr(request.app.state, "plan_draft_store", None)
    if store is None:
        store = PlanDraftStore()
        request.app.state.plan_draft_store = store
    return store


def _is_loopback_hostname(hostname: str | None) -> bool:
    if not hostname:
        return False
    if hostname.lower().rstrip(".") == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def require_loopback(request: Request) -> None:
    client_host = request.client.host if request.client is not None else None
    host_header = request.headers.get("host", "")
    try:
        client_is_loopback = bool(client_host) and ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        client_is_loopback = bool(client_host) and client_host.lower().rstrip(".") == "localhost"
    try:
        request_hostname = urlsplit(f"//{host_header}").hostname
    except ValueError:
        request_hostname = None
    if not client_is_loopback or not _is_loopback_hostname(request_hostname):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "local_access_only", "message": "DAWR local demo APIs are loopback-only."},
        )


def require_same_origin_browser_request(request: Request) -> None:
    """Reject cross-origin browser decisions on the loopback-only demo API."""

    require_loopback(request)
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    if not origin or not host:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "same_origin_required", "message": "Supervisor decisions must come from the local DAWR page."},
        )

    try:
        parsed_origin = urlsplit(origin)
    except ValueError:
        parsed_origin = None
    if (
        parsed_origin is None
        or parsed_origin.scheme != request.url.scheme
        or parsed_origin.netloc.lower() != host.lower()
        or parsed_origin.path not in ("", "/")
        or parsed_origin.query
        or parsed_origin.fragment
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "same_origin_required", "message": "Supervisor decisions must come from the local DAWR page."},
        )

    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site and fetch_site != "same-origin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "same_origin_required", "message": "Cross-origin supervisor decisions are not allowed."},
        )

def get_agent_run_store(request: Request) -> AgentRunStore:
    store = getattr(request.app.state, "agent_run_store", None)
    if store is None:
        path = os.getenv("DAWR_AGENT_RUN_DB")
        store = AgentRunStore(path)
        request.app.state.agent_run_store = store
    return store

