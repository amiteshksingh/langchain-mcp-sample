from __future__ import annotations

import asyncio
import html
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlsplit

from authlib.integrations.base_client.errors import MismatchingStateError, OAuthError
from authlib.integrations.starlette_client import OAuth
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from .main import TRACE_QUEUE, agent_trace, run_agent

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Required environment variable is missing: {name}")
    return value


DISCOVERY_URL = os.getenv(
    "PINGAM_DISCOVERY_URL",
    "http://localhost:8080/am/oauth2/realms/root/realms/sabi/.well-known/openid-configuration",
)
REDIRECT_URI = os.getenv("PINGAM_REDIRECT_URI", "http://mybank.com:9001/oidc/callback")
POST_LOGOUT_URI = os.getenv(
    "PINGAM_POST_LOGOUT_REDIRECT_URI", "http://mybank.com:9001/logged-out"
)
CLIENT_ID = required_env("PINGAM_CLIENT_ID")
SESSION_MAX_AGE = int(os.getenv("SESSION_LIFETIME_MINUTES", "30")) * 60

app = FastAPI(title="PBAC Agentic AI KYC Assistant")
app.add_middleware(
    SessionMiddleware,
    secret_key=required_env("SESSION_SECRET_KEY"),
    session_cookie="kyc_session",
    max_age=SESSION_MAX_AGE,
    same_site="lax",
    https_only=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
)

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
oauth = OAuth()
oauth.register(
    name="pingam",
    client_id=CLIENT_ID,
    client_secret=required_env("PINGAM_CLIENT_SECRET"),
    server_metadata_url=DISCOVERY_URL,
    client_kwargs={
        "scope": os.getenv("PINGAM_SCOPES", "openid profile email"),
        "token_endpoint_auth_method": "client_secret_basic",
    },
)


class ChatRequest(BaseModel):
    query: str
    requestedCustomer: Optional[str] = None


def clear_session(request: Request) -> None:
    request.session.clear()


def safe_local_path(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("/"):
        return False
    parsed = urlsplit(value)
    return not parsed.scheme and not parsed.netloc


def authenticated_claims(request: Request) -> Optional[Dict[str, Any]]:
    auth = request.session.get("auth")
    if not isinstance(auth, dict):
        return None
    user = auth.get("user")
    expires_at = auth.get("expires_at")
    if not isinstance(user, dict) or not user or expires_at is None:
        clear_session(request)
        return None
    try:
        if int(time.time()) >= int(expires_at):
            clear_session(request)
            return None
    except (TypeError, ValueError):
        clear_session(request)
        return None
    return user


def first_claim(claims: Dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        value = claims.get(name)
        if value not in (None, "", []):
            return value
    return default


def normalize_role(value: Any) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    normalized = str(value or "").strip().upper().replace("-", "_").replace(" ", "_")
    return {
        "BRNACH_USER": "BRANCH_USER",
        "BRANCH_USER": "BRANCH_USER",
        "KYC_ANALYST": "KYC_ANALYST",
        "COMPLIANCE_OFFICER": "COMPLIANCE_OFFICER",
    }.get(normalized, "")


def build_user_context(claims: Dict[str, Any]) -> Dict[str, Any]:
    role = normalize_role(first_claim(claims, "role", "userRole", "businessRole"))
    if not role:
        raise PermissionError("PingAM did not provide a supported PBAC role.")
    user_id = first_claim(claims, "email", "preferred_username", "uid", "sub")
    if not user_id:
        raise PermissionError("PingAM did not provide a user identifier.")
    return {
        "userId": str(user_id),
        "userRole": role,
        "department": str(first_claim(claims, "department", default="")),
        "caseAssignment": str(
            first_claim(claims, "caseAssignment", "case_assignment", default="")
        ),
        "purposeOfUse": "KYC_REVIEW",
        "agentId": "kyc-review-agent",
    }


def require_claims(request: Request) -> Dict[str, Any]:
    claims = authenticated_claims(request)
    if claims is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return claims


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "Content-Security-Policy": (
                "default-src 'self'; img-src 'self' data:; "
                "style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "connect-src 'self'; frame-ancestors 'none';"
            ),
        }
    )
    return response


@app.get("/hospitality")
async def hospitality(request: Request):

    request.session["selectedIndustry"] = "hospitality"

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "industry": "hospitality"
        }
    )


@app.get("/banking")
async def banking(request: Request):

    request.session["selectedIndustry"] = "banking"

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "industry": "banking"
        }
    )

@app.get("/health")
async def health() -> Dict[str, str]:
    return {"status": "ok"}


#@app.get("/login")
#async def login(request: Request):
#    if authenticated_claims(request):
#        return RedirectResponse("/", status_code=302)
#    return await oauth.pingam.authorize_redirect(request, REDIRECT_URI)

@app.get("/login")
async def login_page(request: Request):

    if authenticated_claims(request):
        return RedirectResponse("/", status_code=302)

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={}
    )


@app.get("/oidc/callback", name="oidc_callback")
async def oidc_callback(request: Request):
    try:
        token = await oauth.pingam.authorize_access_token(request)
        print("\n===== TOKEN =====")
        print(token)
        if not isinstance(token, dict):
            raise OAuthError(error="invalid_token_response")

        metadata = await oauth.pingam.load_server_metadata()

        userinfo_endpoint = metadata.get(
            "userinfo_endpoint"
        )

        print(
            "\n===== USERINFO ENDPOINT ====="
        )
        print(userinfo_endpoint)

        response = await oauth.pingam.get(
            userinfo_endpoint,
            token=token,
        )

        response.raise_for_status()

        userinfo = response.json()

        print(
            "\n===== USERINFO RESPONSE ====="
        )
        print(userinfo)
        if not isinstance(userinfo, dict):
            metadata = await oauth.pingam.load_server_metadata()
            endpoint = metadata.get("userinfo_endpoint")
            if not endpoint:
                raise OAuthError(error="missing_userinfo_endpoint")
            response = await oauth.pingam.get(endpoint, token=token)
            response.raise_for_status()
            userinfo = response.json()

        if not isinstance(userinfo, dict) or not userinfo.get("sub"):
            raise OAuthError(error="invalid_userinfo")

        expires_at = token.get("expires_at")
        if expires_at is None:
            expires_at = int(time.time()) + int(token.get("expires_in", 300))

        destination = request.session.get("post_login_redirect", "/")
        if not safe_local_path(destination):
            destination = "/"

        request.session.clear()
        request.session["auth"] = {
            "user": dict(userinfo),
            "id_token": token.get("id_token"),
            "expires_at": int(expires_at),
        }
        print(
            "\n===== SESSION USER ====="
        )
        print(
            request.session["auth"]["user"]
        )
        return RedirectResponse(destination, status_code=302)

    except MismatchingStateError:
        clear_session(request)
        return RedirectResponse(
            "/auth/error?message=OIDC+state+validation+failed", status_code=302
        )
    except OAuthError as exc:
        clear_session(request)
        message = exc.description or exc.error or "OIDC authentication failed"
        return RedirectResponse(
            f"/auth/error?{urlencode({'message': message})}", status_code=302
        )
    except Exception:
        clear_session(request)
        return RedirectResponse("/auth/error?message=Authentication+failed", status_code=302)

@app.get("/debug/session")
async def debug_session(request: Request):
    return request.session

@app.get("/debug/userinfo")
async def debug_userinfo(request: Request):
    auth = request.session.get("auth", {})
    return auth.get("user", {})

@app.get("/oidc/login")
async def oidc_login(request: Request):

    metadata = await oauth.pingam.load_server_metadata()

    print(
        "\n===== OIDC METADATA ====="
    )

    print(metadata)

    return await oauth.pingam.authorize_redirect(
        request,
        REDIRECT_URI
    )

@app.get("/logout")
async def logout(request: Request):
    auth = request.session.get("auth")
    id_token = auth.get("id_token") if isinstance(auth, dict) else None
    clear_session(request)
    try:
        metadata = await oauth.pingam.load_server_metadata()
        endpoint = metadata.get("end_session_endpoint")
        if endpoint and id_token:
            query = urlencode(
                {
                    "id_token_hint": id_token,
                    "post_logout_redirect_uri": POST_LOGOUT_URI,
                    "client_id": CLIENT_ID,
                }
            )
            return RedirectResponse(f"{endpoint}?{query}", status_code=302)
    except Exception:
        pass
    return RedirectResponse("/logged-out", status_code=302)


@app.get("/logged-out", response_class=HTMLResponse)
async def logged_out(request: Request):

    clear_session(request)

    return templates.TemplateResponse(
        request=request,
        name="logged_out.html",
        context={}
    )

@app.get("/auth/error", response_class=HTMLResponse)
async def auth_error(request: Request):

    message = request.query_params.get(
        "message",
        "Authentication failed"
    )

    return templates.TemplateResponse(
        request=request,
        name="auth_error.html",
        context={"message": message}
    )
    


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    claims = authenticated_claims(request)
    industry = request.session.get("selectedIndustry","hospitality")
    if claims is None:
        request.session["post_login_redirect"] = "/"
        return RedirectResponse("/login", status_code=302)
    try:
        context = build_user_context(claims)
    except PermissionError as exc:
        return HTMLResponse(str(exc), status_code=403)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"user": claims, "user_context": context, "industry": industry},
    )


@app.get("/api/session")
async def session_details(request: Request):
    claims = require_claims(request)
    try:
        context = build_user_context(claims)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"authenticated": True, "user": context}


@app.post("/chat")
async def chat(request: Request, req: ChatRequest):
    claims = require_claims(request)
    question = req.query.strip()
    if not question:
        raise HTTPException(status_code=400, detail="A query is required.")
    if len(question) > 4000:
        raise HTTPException(status_code=400, detail="The query is too long.")
    try:
        context = build_user_context(claims)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    context["userName"] = (req.requestedCustomer or "").strip() or "ABC Corp"

    # Browser-supplied identity attributes are not accepted. The human
    # identity and authorization context come only from PingAM claims.
    agent_trace.clear()
    while not TRACE_QUEUE.empty():
        TRACE_QUEUE.get()
    return await asyncio.to_thread(run_agent, question, context)


@app.get("/stream")
async def stream_trace(request: Request):
    require_claims(request)

    async def events():
        while True:
            while not TRACE_QUEUE.empty():
                message = str(TRACE_QUEUE.get()).replace("\n", "\\n")
                yield f"data: {message}\n\n"
            await asyncio.sleep(0.1)

    return StreamingResponse(events(), media_type="text/event-stream")


@app.get("/trace-ui", response_class=HTMLResponse)
async def trace_ui(request: Request):
    if authenticated_claims(request) is None:
        request.session["post_login_redirect"] = "/trace-ui"
        return RedirectResponse("/login", status_code=302)
    return HTMLResponse(
        """<!doctype html><html><head><title>Agent Audit Console</title>
        <style>body{background:#111;color:#00ff66;font-family:Consolas}#trace{padding:20px;white-space:pre-wrap}</style>
        </head><body><div id="trace">Waiting for trace...</div><script>
        const d=document.getElementById('trace'),s=new EventSource('/stream');
        s.onmessage=e=>{if(d.innerText==='Waiting for trace...')d.innerText='';d.innerText+=e.data+'\n';};
        </script></body></html>"""
    )


@app.exception_handler(HTTPException)
async def handle_http_error(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
