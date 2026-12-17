from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone
import json
import queue
import base64
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlsplit

from authlib.integrations.base_client.errors import MismatchingStateError, OAuthError
from authlib.integrations.starlette_client import OAuth
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .agent_nhi import authenticate_agent_workload
from .config import load_settings
from .main import TRACE_QUEUE, agent_trace, run_agent, auth_trace

from .spiffe_keycloak_auth import (
    SpiffeClientConfig,
    SpiffeOAuthError,
    fetch_jwt_svid,
    exchange_authorization_code,
    fetch_userinfo,
)


BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parents[1]
STATIC_DIR = BASE_DIR / "static"

load_dotenv(PROJECT_ROOT / ".env")

settings = load_settings()


def required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Required environment variable is missing: {name}")
    return value


SESSION_MAX_AGE = int(os.getenv("SESSION_LIFETIME_MINUTES", "30")) * 60

INDUSTRY_CONTEXT = {
    "banking": {
        "purposeOfUse": "KYC_REVIEW",
        "agentId": "kyc-review-agent",
        "expectedSpiffeId": os.getenv(
            "BANKING_AGENT_SPIFFE_ID",
            "spiffe://mybank.com/agent/kyc-review",
        ),
        "defaultSubject": "ABC Corp",
        "allowedMcpTools": [
            "get_customer_risk_profile_tool",
            "get_customer_sensitive_details",
        ],
    },
    "hospitality": {
        "purposeOfUse": "REFUND_RESOLUTION",
        "agentId": "guest-service-agent",
        "expectedSpiffeId": os.getenv(
            "HOSPITALITY_AGENT_SPIFFE_ID",
            "spiffe://mybank.com/agent/guest-service",
        ),
        "defaultSubject": "Jordan Taylor",
        "allowedMcpTools": [
            "get_passenger_reservation_tool",
            "get_passenger_loyalty_profile_tool",
            "get_passenger_refund_status_tool",
        ],
    },
}

SUPPORTED_INDUSTRIES = set(INDUSTRY_CONTEXT)
ALLOWED_PURPOSES = {
    "KYC_REVIEW",
    "RESERVATION_SUPPORT",
    "REFUND_RESOLUTION",
    "LOYALTY_SUPPORT",
    "CUSTOMER_SUPPORT",
}


def normalize_request_purpose(value: Any) -> str:
    purpose = str(value or "").strip().upper()
    if not purpose:
        raise HTTPException(status_code=400, detail="Business Purpose is required.")
    if purpose not in ALLOWED_PURPOSES:
        raise HTTPException(
            status_code=400,
            detail=(
                "Unsupported Business Purpose. Expected one of: "
                + ", ".join(sorted(ALLOWED_PURPOSES))
            ),
        )
    return purpose


def normalize_service_case_id(value: Any) -> str:
    case_id = str(value or "").strip()
    if not case_id:
        raise HTTPException(status_code=400, detail="Service Case ID is required.")
    if len(case_id) > 200:
        raise HTTPException(status_code=400, detail="Service Case ID is too long.")
    if any(ord(character) < 32 for character in case_id):
        raise HTTPException(status_code=400, detail="Service Case ID contains invalid characters.")
    return case_id

def build_spiffe_client_config(
    industry: str,
) -> SpiffeClientConfig:

    industry = normalize_industry(
        industry
    )

    if industry == "banking":

        return SpiffeClientConfig(
            industry="banking",

            client_id=(
                settings
                .keycloak_banking_client_id
            ),

            spiffe_id=(
                settings
                .keycloak_banking_spiffe_id
            ),

            redirect_uri=(
                settings
                .keycloak_banking_redirect_uri
            ),
        )

    return SpiffeClientConfig(
        industry="hospitality",

        client_id=(
            settings
            .keycloak_hospitality_client_id
        ),

        spiffe_id=(
            settings
            .keycloak_hospitality_spiffe_id
        ),

        redirect_uri=(
            settings
            .keycloak_hospitality_redirect_uri
        ),
    )
def keycloak_token_endpoint() -> str:

    return (
        f"{settings.keycloak_base_url}"
        f"/realms/"
        f"{settings.keycloak_realm}"
        f"/protocol/openid-connect/token"
    )

def keycloak_userinfo_endpoint() -> str:

    return (
        f"{settings.keycloak_base_url}"
        f"/realms/"
        f"{settings.keycloak_realm}"
        f"/protocol/openid-connect/userinfo"
    )

app = FastAPI(title="Secure Multi-Industry Agentic AI Platform")
app.add_middleware(
    SessionMiddleware,
    secret_key=required_env("SESSION_SECRET_KEY"),
    session_cookie="agentic_ai_session",
    max_age=SESSION_MAX_AGE,
    same_site="lax",
    https_only=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
)
app.mount(
    "/static",
    StaticFiles(
        directory=str(STATIC_DIR)
    ),
    name="static",
)
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
oauth = OAuth()

def format_jwt_timestamp(
    timestamp: int | str | None,
) -> str:

    if timestamp is None:
        return "N/A"

    try:

        value = int(timestamp)

        return (
            datetime
            .fromtimestamp(
                value,
                tz=timezone.utc,
            )
            .strftime(
                "%Y-%m-%d %H:%M:%S UTC"
            )
        )

    except (
        TypeError,
        ValueError,
        OSError,
    ):

        return str(timestamp)

def decode_jwt_part(
    token: str,
    part_index: int,
) -> dict[str, Any]:

    parts = str(token or "").split(".")

    if len(parts) != 3:
        raise RuntimeError(
            "SPIRE returned an invalid JWT-SVID."
        )

    encoded = parts[part_index]

    encoded += "=" * (
        -len(encoded) % 4
    )

    try:

        decoded = base64.urlsafe_b64decode(
            encoded.encode("ascii")
        )

        value = json.loads(
            decoded.decode("utf-8")
        )

    except Exception as exc:

        raise RuntimeError(
            "Unable to decode SPIFFE JWT-SVID."
        ) from exc

    if not isinstance(value, dict):
        raise RuntimeError(
            "Unexpected JWT-SVID structure."
        )

    return value

def oauth_spiffe_id_for_industry(
    industry: str,
) -> str:

    industry = normalize_industry(
        industry
    )

    if industry == "banking":
        return (
            settings
            .keycloak_banking_spiffe_id
        )

    return (
        settings
        .keycloak_hospitality_spiffe_id
    )

def fetch_keycloak_client_assertion_sync(
    *,
    industry: str,
) -> str:

    expected_spiffe_id = (
        oauth_spiffe_id_for_industry(
            industry
        )
    )

    audience = (
        settings.keycloak_spiffe_audience
    )

    command = [
        settings.spire_agent_binary,
        "api",
        "fetch",
        "jwt",
        "-socketPath",
        settings.spiffe_workload_api_socket,
        "-audience",
        audience,
        "-spiffeID",
        expected_spiffe_id,
    ]

    try:

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    except subprocess.TimeoutExpired as exc:

        raise RuntimeError(
            "Timed out while requesting a "
            "JWT-SVID from SPIRE."
        ) from exc

    except OSError as exc:

        raise RuntimeError(
            "Unable to execute the SPIRE Agent."
        ) from exc


    if result.returncode != 0:

        safe_error = (
            result.stderr.strip()
            or
            "SPIRE JWT-SVID request failed."
        )

        raise RuntimeError(
            safe_error
        )


    assertion = extract_jwt_from_spire_output(
        result.stdout
    )

    validate_client_assertion_locally(
        assertion=assertion,
        expected_spiffe_id=expected_spiffe_id,
        expected_audience=audience,
    )

    return assertion

def extract_jwt_from_spire_output(
    output: str,
) -> str:

    candidates = []

    for token in str(
        output or ""
    ).replace(
        "\n",
        " ",
    ).split():

        cleaned = token.strip(
            " \t\r\n\"',"
        )

        if cleaned.count(".") == 2:
            candidates.append(
                cleaned
            )

    if len(candidates) != 1:
        raise RuntimeError(
            "Expected exactly one JWT-SVID "
            "from SPIRE."
        )

    return candidates[0]

def validate_client_assertion_locally(
    *,
    assertion: str,
    expected_spiffe_id: str,
    expected_audience: str,
) -> None:

    header = decode_jwt_part(
        assertion,
        0,
    )

    claims = decode_jwt_part(
        assertion,
        1,
    )


    algorithm = str(
        header.get(
            "alg",
            "",
        )
    )

    if algorithm not in {
        "ES256",
        "ES384",
        "RS256",
    }:
        raise RuntimeError(
            "Unexpected JWT-SVID signing "
            f"algorithm: {algorithm}"
        )


    subject = str(
        claims.get(
            "sub",
            "",
        )
    )

    if subject != expected_spiffe_id:
        raise RuntimeError(
            "SPIRE returned the wrong "
            "workload identity."
        )


    audience = claims.get(
        "aud"
    )

    if isinstance(audience, str):
        audiences = [audience]

    elif isinstance(audience, list):
        audiences = [
            str(item)
            for item in audience
        ]

    else:
        audiences = []


    if audiences != [
        expected_audience
    ]:
        raise RuntimeError(
            "JWT-SVID audience does not "
            "exactly match the Keycloak realm."
        )


    expiration = int(
        claims.get(
            "exp",
            0,
        )
    )

    now = int(
        time.time()
    )

    if expiration <= now:
        raise RuntimeError(
            "SPIRE returned an expired "
            "JWT-SVID."
        )


    if expiration - now > 900:
        raise RuntimeError(
            "JWT-SVID lifetime exceeds the "
            "portal's 15-minute safety limit."
        )
async def fetch_keycloak_client_assertion(
    *,
    industry: str,
) -> str:

    return await asyncio.to_thread(
        fetch_keycloak_client_assertion_sync,
        industry=industry,
    )

def register_oidc_clients() -> None:
    """
    Register all configured OIDC clients.

    PingAM:
      - registered only when PingAM configuration exists
      - continues using client_secret_basic

    Keycloak:
      - Banking and Hospitality are always registered
        when their client IDs and metadata URL exist
      - SPIFFE mode does NOT configure a static client secret
      - the JWT-SVID is supplied explicitly during the
        authorization-code token exchange
    """

    # =====================================================
    # PingAM
    # =====================================================

    if (
        settings.pingam_server_metadata_url
        and settings.pingam_client_id
    ):

        oauth.register(
            name="pingam",

            client_id=(
                settings.pingam_client_id
            ),

            client_secret=(
                settings.pingam_client_secret
            ),

            server_metadata_url=(
                settings.pingam_server_metadata_url
            ),

            client_kwargs={
                "scope":
                    settings.pingam_scope,

                "token_endpoint_auth_method":
                    "client_secret_basic",
            },
        )

        print(
            "[OIDC] Registered PingAM client",
            flush=True,
        )


    # =====================================================
    # Keycloak common validation
    # =====================================================

    if not settings.keycloak_server_metadata_url:

        print(
            "[OIDC] Keycloak metadata URL "
            "not configured; Keycloak clients "
            "will not be registered.",
            flush=True,
        )

        return


    keycloak_auth_mode = str(
        settings.keycloak_client_auth_mode
        or "secret"
    ).strip().lower()


    # =====================================================
    # Keycloak Banking
    # =====================================================

    if settings.keycloak_banking_client_id:

        banking_register_args = {
            "name":
                "keycloak_banking",

            "client_id":
                settings
                .keycloak_banking_client_id,

            "server_metadata_url":
                settings
                .keycloak_server_metadata_url,

            "client_kwargs": {
                "scope":
                    settings.keycloak_scope,

                "token_endpoint_auth_method":
                    (
                        "none"
                        if keycloak_auth_mode
                        == "spiffe"
                        else "client_secret_basic"
                    ),
            },
        }


        # Static secret is supplied only in legacy/rollback mode.
        if keycloak_auth_mode != "spiffe":

            banking_register_args[
                "client_secret"
            ] = (
                settings
                .keycloak_banking_client_secret
            )


        oauth.register(
            **banking_register_args
        )


        print(
            "[OIDC] Registered Keycloak Banking "
            f"client; auth_mode={keycloak_auth_mode}",
            flush=True,
        )


    # =====================================================
    # Keycloak Hospitality
    # =====================================================

    if settings.keycloak_hospitality_client_id:

        hospitality_register_args = {
            "name":
                "keycloak_hospitality",

            "client_id":
                settings
                .keycloak_hospitality_client_id,

            "server_metadata_url":
                settings
                .keycloak_server_metadata_url,

            "client_kwargs": {
                "scope":
                    settings.keycloak_scope,

                "token_endpoint_auth_method":
                    (
                        "none"
                        if keycloak_auth_mode
                        == "spiffe"
                        else "client_secret_basic"
                    ),
            },
        }


        # Static secret is supplied only in legacy/rollback mode.
        if keycloak_auth_mode != "spiffe":

            hospitality_register_args[
                "client_secret"
            ] = (
                settings
                .keycloak_hospitality_client_secret
            )


        oauth.register(
            **hospitality_register_args
        )


        print(
            "[OIDC] Registered Keycloak Hospitality "
            f"client; auth_mode={keycloak_auth_mode}",
            flush=True,
        )


register_oidc_clients()


def clear_session(
    request: Request,
    *,
    preserve_auth_trace: bool = False,
) -> None:
    """
    Clear the application session.

    When preserve_auth_trace=True, authentication trace events
    are retained so /trace-ui can replay authentication events
    that occurred before the SSE connection was opened.
    """

    auth_trace_events = []

    if preserve_auth_trace:

        auth_trace_events = list(
            request.session.get(
                "auth_trace",
                [],
            )
        )

    request.session.clear()

    if (
        preserve_auth_trace
        and auth_trace_events
    ):

        request.session[
            "auth_trace"
        ] = auth_trace_events


def safe_local_path(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("/"):
        return False
    parsed = urlsplit(value)
    return not parsed.scheme and not parsed.netloc


def normalize_industry(value: str | None) -> str:
    industry = str(value or "").strip().lower()
    if industry not in SUPPORTED_INDUSTRIES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported industry. Expected banking or hospitality.",
        )
    return industry


def selected_industry(request: Request) -> str:
    value = (
        request.session.get("industry")
        or request.session.get("selectedIndustry")
        or request.session.get("login_industry")
        or "hospitality"
    )
    industry = str(value).strip().lower()
    return industry if industry in INDUSTRY_CONTEXT else "hospitality"


def oidc_client_name(*, provider: str, industry: str) -> str:
    provider = str(provider).strip().lower()
    industry = normalize_industry(industry)

    if provider == "pingam":
        return "pingam"
    if provider == "keycloak":
        return (
            "keycloak_banking"
            if industry == "banking"
            else "keycloak_hospitality"
        )

    raise HTTPException(
        status_code=500,
        detail=f"Unsupported IAM provider: {provider}",
    )


def oidc_callback_url(*, provider: str, industry: str) -> str:
    provider = str(provider).strip().lower()
    industry = normalize_industry(industry)

    if provider == "keycloak":
        return (
            settings.keycloak_banking_redirect_uri
            if industry == "banking"
            else settings.keycloak_hospitality_redirect_uri
        )

    return f"{settings.app_base_url}/oidc/callback"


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


def first_claim(
    claims: Dict[str, Any],
    *names: str,
    default: Any = None,
) -> Any:
    for name in names:
        value = claims.get(name)
        if value not in (None, "", []):
            return value
    return default


def normalize_role(value: Any) -> str:
    if isinstance(value, list):
        if len(value) != 1:
            return ""
        value = value[0]

    normalized = (
        str(value or "")
        .strip()
        .upper()
        .replace("-", "_")
        .replace(" ", "_")
    )

    return {
        "BRNACH_USER": "BRANCH_USER",
        "BRANCH_USER": "BRANCH_USER",
        "KYC_ANALYST": "KYC_ANALYST",
        "COMPLIANCE_OFFICER": "COMPLIANCE_OFFICER",
        "CUSTOMER_SERVICE_AGENT": "CUSTOMER_SERVICE_AGENT",
        "SERVICE_REPRESENTATIVE": "CUSTOMER_SERVICE_AGENT",
        "REFUND_SPECIALIST": "REFUND_SPECIALIST",
        "LOYALTY_SPECIALIST": "LOYALTY_SPECIALIST",
        "SUPERVISOR": "SUPERVISOR",
    }.get(normalized, "")


def build_user_context(
    claims: Dict[str, Any],
    industry: str,
) -> Dict[str, Any]:
    industry = normalize_industry(industry)

    role = normalize_role(
        first_claim(
            claims,
            "role",
            "userRole",
            "businessRole",
            "employeeType",
        )
    )
    if not role:
        raise PermissionError(
            "The identity provider did not provide exactly one supported PBAC role."
        )

    user_id = first_claim(
        claims,
        "email",
        "preferred_username",
        "uid",
        "sub",
    )
    if not user_id:
        raise PermissionError(
            "The identity provider did not provide a user identifier."
        )

    cfg = INDUSTRY_CONTEXT[industry]

    return {
        "userId": str(user_id),
        "userName": str(
            first_claim(
                claims,
                "name",
                "preferred_username",
                default=user_id,
            )
        ),
        "userRole": role,
        "department": str(
            first_claim(
                claims,
                "department",
                "departmentNumber",
                default="",
            )
        ),
        "caseAssignment": str(
            first_claim(
                claims,
                "caseAssignment",
                "case_assignment",
                "description",
                default="",
            )
        ),
        "purposeOfUse": cfg["purposeOfUse"],
        "agentId": cfg["agentId"],
        "industry": industry,
        "expectedSpiffeId": cfg["expectedSpiffeId"],
        "allowedMcpTools": list(cfg["allowedMcpTools"]),
    }


def validate_oidc_claims(
    *,
    claims: Dict[str, Any],
    expected_industry: str,
    provider: str,
) -> None:
    expected_industry = normalize_industry(expected_industry)
    provider = str(provider).strip().lower()

    required_claims = {
        "sub",
        "email",
        "role",
        "department",
        "caseAssignment",
    }
    if provider == "keycloak":
        required_claims.add("industry")

    missing = sorted(
        name
        for name in required_claims
        if not claims.get(name)
    )
    if missing:
        raise HTTPException(
            status_code=403,
            detail=(
                "OIDC identity is missing required claims: "
                + ", ".join(missing)
            ),
        )

    normalized_role = normalize_role(claims.get("role"))
    if not normalized_role:
        raise HTTPException(
            status_code=403,
            detail="Exactly one supported PBAC business role is required.",
        )
    claims["role"] = normalized_role

    banking_roles = {
        "KYC_ANALYST",
        "COMPLIANCE_OFFICER",
        "BRANCH_USER",
    }
    hospitality_roles = {
        "CUSTOMER_SERVICE_AGENT",
        "LOYALTY_SPECIALIST",
        "REFUND_SPECIALIST",
        "SUPERVISOR",
    }
    valid_roles = (
        banking_roles
        if expected_industry == "banking"
        else hospitality_roles
    )
    if normalized_role not in valid_roles:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Role {normalized_role} is not valid for "
                f"industry {expected_industry}."
            ),
        )

    token_industry_value = claims.get("industry")
    if token_industry_value not in (None, ""):
        token_industry = str(token_industry_value).strip().lower()
        if token_industry != expected_industry:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Authenticated user industry does not match the "
                    "selected application. "
                    f"Token industry={token_industry}; "
                    f"selected industry={expected_industry}"
                ),
            )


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
        context={"industry": "hospitality"},
    )


@app.get("/banking")
async def banking(request: Request):
    request.session["selectedIndustry"] = "banking"
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"industry": "banking"},
    )


@app.get("/health")
async def health() -> Dict[str, str]:
    return {
        "status": "ok",
        "iamProvider": settings.iam_provider,
    }

@app.get("/.well-known/nhi")
def nhi_metadata():
    return {
        "id": "travelassist-agent",
        "name": "TravelAssist",
        "type": "AI_AGENT",
        "framework": "LangChain",
        "environment": "DEV",
        "spiffeId": "spiffe://mybank.local/agent/travelassist",
        "mcpServers": [
            "http://localhost:9001/mcp"
        ]
    }

@app.get("/login")
async def login_page(request: Request):
    if authenticated_claims(request):
        return RedirectResponse("/", status_code=302)

    industry = selected_industry(request)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"industry": industry},
    )


@app.get("/oidc/login")
async def oidc_login(
    request: Request,
    industry: str | None = None,
):

    #
    # Prefer explicit query parameter.
    # Otherwise use the industry already selected
    # by /banking or /hospitality.
    #
    if industry:

        industry = normalize_industry(
            industry
        )

    else:

        industry = selected_industry(
            request
        )

    provider = str(
        settings.iam_provider
    ).strip().lower()

    client_name = oidc_client_name(
        provider=provider,
        industry=industry,
    )

    client = oauth.create_client(
        client_name
    )

    if client is None:

        raise HTTPException(
            status_code=500,
            detail=(
                f"OIDC client is not registered: "
                f"{client_name}"
            ),
        )

    destination = request.session.get(
        "post_login_redirect",
        "/",
    )

    if not safe_local_path(
        destination
    ):

        destination = "/"

    #
    # Preserve values before clearing old session.
    #
    clear_session(
        request,
        preserve_auth_trace=True,
    )

    request.session.update(
        {
            "login_industry":
                industry,

            "selectedIndustry":
                industry,

            "iam_provider":
                provider,

            "oidc_client_name":
                client_name,

            "post_login_redirect":
                destination,
        }
    )

    redirect_uri = oidc_callback_url(
        provider=provider,
        industry=industry,
    )
    auth_trace(
    request,"[STEP 1] HUMAN AUTHENTICATION")

    auth_trace(
    request,"---- Description ----")

    auth_trace(
    request,
        "The user must need to be authenticated before accessing Agentic Portal."
        "User is redirected to the configured IDP for OIDC authentication."
    )

    auth_trace(
    request,"---- End ----")

    auth_trace(
    request,
        f"[OIDC] Identity Provider: {provider}"
    )

    auth_trace(
    request,
        f"[OIDC] Redirect URI : {redirect_uri}"
    )

    auth_trace(
    request,
        "[OIDC] Starting OIDC Authorization Code Flow using SPIFFE short-lived client credential (JWT-SVID) for federated client authentication."
    )
   

    return await client.authorize_redirect(
        request,
        redirect_uri,
    )


async def process_oidc_callback(
    request: Request,
    *,
    callback_industry: str,
) -> RedirectResponse:

    callback_industry = normalize_industry(
        callback_industry
    )

    # ---------------------------------------------------------
    # 1. Validate callback belongs to the login transaction
    # ---------------------------------------------------------

    session_industry = str(
        request.session.get(
            "login_industry",
            "",
        )
    ).strip().lower()

    if session_industry != callback_industry:

        clear_session(request)

        return RedirectResponse(
            "/auth/error?"
            "message=OIDC+callback+industry+mismatch",
            status_code=302,
        )


    provider = str(
        request.session.get(
            "iam_provider",
            settings.iam_provider,
        )
    ).strip().lower()


    client_name = str(
        request.session.get(
            "oidc_client_name",
            "",
        )
    )


    expected_client_name = oidc_client_name(
        provider=provider,
        industry=callback_industry,
    )


    if client_name != expected_client_name:

        clear_session(request)

        return RedirectResponse(
            "/auth/error?"
            "message=OIDC+client+mismatch",
            status_code=302,
        )


    client = oauth.create_client(
        client_name
    )


    if client is None:

        clear_session(request)

        return RedirectResponse(
            "/auth/error?"
            "message=OIDC+client+is+unavailable",
            status_code=302,
        )


    # ---------------------------------------------------------
    # 2. Preserve destination BEFORE clearing session
    # ---------------------------------------------------------

    destination = request.session.get(
        "post_login_redirect",
        "/",
    )


    if not safe_local_path(
        destination
    ):

        destination = "/"


    try:

        claims: dict[str, Any] = {}

        # =====================================================
        # KEYCLOAK + SPIFFE FEDERATED CLIENT AUTHENTICATION
        # =====================================================

        if (
            provider == "keycloak"
            and
            settings.keycloak_client_auth_mode
            == "spiffe"
        ):

            # -------------------------------------------------
            # 3. Validate Keycloak callback parameters
            # -------------------------------------------------

            error = request.query_params.get(
                "error"
            )

            if error:

                description = (
                    request.query_params.get(
                        "error_description",
                        "",
                    )
                )

                raise SpiffeOAuthError(
                    description
                    or error
                )


            code = request.query_params.get(
                "code"
            )


            state = request.query_params.get(
                "state"
            )


            if not code:

                raise SpiffeOAuthError(
                    "Authorization code was not "
                    "returned by Keycloak."
                )


            if not state:

                raise SpiffeOAuthError(
                    "OIDC state was not returned "
                    "by Keycloak."
                )


            # -------------------------------------------------
            # 4. Build industry-specific OAuth workload config
            # -------------------------------------------------

            spiffe_client = (
                build_spiffe_client_config(
                    callback_industry
                )
            )

            auth_trace(request,"[STEP 2] AGENTIC APP/PORTAL AUTHENTICATION")

            auth_trace(request,"---- Description ----")

            auth_trace(request,
                "The portal or OIDC client/service provider authenticates itself to Keycloak OIDC Provider "
                " using a short-lived SPIFFE JWT-SVID issued dynamically by SPIRE."
                "No static OAuth client id and secret is used."
                "Once client is authenticated, the authorization code is redeemed for an access token and user claims are fetched from Keycloak."
            )

            auth_trace(request,"---- End ----")

            auth_trace(request,
                f"[SPIFFE] OAuth Client: {spiffe_client.client_id}"
            )

            auth_trace(request,
                f"[SPIFFE] Client Identity: {spiffe_client.spiffe_id}"
            )

            

            # -------------------------------------------------
            # 5. Fetch fresh short-lived JWT-SVID from SPIRE
            # -------------------------------------------------

            client_assertion = (
                await fetch_jwt_svid(

                    spire_agent_binary=(
                        settings.spire_agent_binary
                    ),

                    workload_api_socket=(
                        settings
                        .spiffe_workload_api_socket
                    ),

                    audience=(
                        settings
                        .keycloak_spiffe_audience
                    ),

                    spiffe_id=(
                        spiffe_client.spiffe_id
                    ),
                )
            )
            # IMPORTANT:
            # Never print client_assertion.
            auth_trace(request,
                "[SPIFFE] JWT-SVID fetched from SPIRE; "
                f"{client_assertion}"
            )
            jwt_header = decode_jwt_part(
                client_assertion,
                0
            )

            jwt_claims = decode_jwt_part(
                client_assertion,
                1
            )
            auth_trace(
                request,
                "===== JWT-SVID CLAIMS =====",
            )

            auth_trace(
                request,
                f"[JWT-SVID] Subject: "
                f"{jwt_claims.get('sub')}",
            )

            auth_trace(
                request,
                f"[JWT-SVID] Audience: "
                f"{jwt_claims.get('aud')}",
            )

            auth_trace(
                request,
                f"[JWT-SVID] Issued At: "
                f"{format_jwt_timestamp(jwt_claims.get('iat'))}",
            )

            auth_trace(
                request,
                f"[JWT-SVID] Expires At: "
                f"{format_jwt_timestamp(jwt_claims.get('exp'))}",
            )

            auth_trace(
                request,
                f"[JWT-SVID] Algorithm: "
                f"{jwt_header.get('alg')}",
            )

            auth_trace(
                request,
                f"[JWT-SVID] Key ID: "
                f"{jwt_header.get('kid')}",
            )

            auth_trace(
                request,
                "===== END JWT-SVID CLAIMS =====",
            )

            


            # -------------------------------------------------
            # 6. Redeem authorization code using JWT-SVID
            # -------------------------------------------------

            auth_trace(request,
                "[KEYCLOAK] Redeeming authorization code using "
                "SPIFFE federated client authentication"
            )
            token = (
                await exchange_authorization_code(

                    token_endpoint=(
                        keycloak_token_endpoint()
                    ),

                    code=code,

                    client=spiffe_client,

                    client_assertion=(
                        client_assertion
                    ),
                )
            )

            auth_trace(request,
                "[CLIENT AUTH SUCCESS] "
                "Keycloak accepted the SPIFFE JWT-SVID"
            )

            # -------------------------------------------------
            # 7. Retrieve authenticated human identity
            # -------------------------------------------------

            claims = (
                await fetch_userinfo(

                    userinfo_endpoint=(
                        keycloak_userinfo_endpoint()
                    ),

                    token=token,
                )
            )


        # =====================================================
        # EXISTING PINGAM / LEGACY OIDC PATH
        # =====================================================

        else:

            token = (
                await client
                .authorize_access_token(
                    request
                )
            )


            if not isinstance(
                token,
                dict,
            ):

                raise OAuthError(
                    error="invalid_token_response"
                )


            raw_claims = token.get(
                "userinfo"
            )


            claims = (
                dict(raw_claims)
                if isinstance(
                    raw_claims,
                    dict,
                )
                else {}
            )


            # -------------------------------------------------
            # Fetch UserInfo only when token claims are incomplete
            # -------------------------------------------------

            required = {
                "sub",
                "email",
                "role",
                "department",
                "caseAssignment",
            }


            if provider == "keycloak":

                required.add(
                    "industry"
                )


            if not required.issubset(
                claims.keys()
            ):

                metadata = (
                    await client
                    .load_server_metadata()
                )


                userinfo_endpoint = (
                    metadata.get(
                        "userinfo_endpoint"
                    )
                )


                if not userinfo_endpoint:

                    raise OAuthError(
                        error=(
                            "missing_userinfo_endpoint"
                        )
                    )


                response = await client.get(
                    userinfo_endpoint,
                    token=token,
                )


                response.raise_for_status()


                userinfo = response.json()


                if not isinstance(
                    userinfo,
                    dict,
                ):

                    raise OAuthError(
                        error="invalid_userinfo"
                    )


                claims.update(
                    userinfo
                )


        # =====================================================
        # 8. Validate authenticated HUMAN claims
        # =====================================================

        validate_oidc_claims(
            claims=claims,
            expected_industry=(
                callback_industry
            ),
            provider=provider,
        )


        # =====================================================
        # 9. Build trusted application context
        # =====================================================

        user_context = build_user_context(
            claims,
            callback_industry,
        )

        # =====================================================
        # 9a. Add authenticated OAuth workload identity
        # =====================================================

        if (
            provider == "keycloak"
            and
            settings.keycloak_client_auth_mode == "spiffe"
        ):

            user_context["oauthClientId"] = (
                spiffe_client.client_id
            )

            user_context["oauthClientSpiffeId"] = (
                spiffe_client.spiffe_id
            )

            user_context["oauthClientAuthType"] = (
                "SPIFFE JWT-SVID"
            )

            user_context["staticClientSecretUsed"] = False


            print(
                "===== TRUSTED USER CONTEXT =====",
                flush=True,
            )

            print(
                f"OAuth Client ID      : "
                f"{user_context.get('oauthClientId')}",
                flush=True,
            )

            print(
                f"OAuth Client SPIFFE  : "
                f"{user_context.get('oauthClientSpiffeId')}",
                flush=True,
            )

            print(
                f"OAuth Client Auth    : "
                f"{user_context.get('oauthClientAuthType')}",
                flush=True,
            )

            print(
                f"Static Secret Used   : "
                f"{user_context.get('staticClientSecretUsed')}",
                flush=True,
            )

            print(
                "================================",
                flush=True,
            )
        # =====================================================
        # 10. Determine application session expiry
        # =====================================================

        expires_at = token.get(
            "expires_at"
        )


        if expires_at is None:

            try:

                expires_in = int(
                    token.get(
                        "expires_in",
                        300,
                    )
                )

            except (
                TypeError,
                ValueError,
            ):

                expires_in = 300


            expires_at = (
                int(time.time())
                + expires_in
            )


        # =====================================================
        # 11. Replace temporary OAuth session context
        #     with compact authenticated application session
        # =====================================================

        clear_session(
            request
        )


        request.session.update(
            {

                "authenticated":
                    True,

                "selectedIndustry":
                    callback_industry,

                "industry":
                    callback_industry,

                "iam_provider":
                    provider,


                # Human identity only.
                # Do not store access token / refresh token /
                # JWT-SVID in the cookie-backed session.

                "auth": {

                    "user":
                        claims,

                    "expires_at":
                        int(
                            expires_at
                        ),
                },


                "user_context":
                    user_context,
            }
        )

        return RedirectResponse(
            destination,
            status_code=302,
        )


    # =========================================================
    # SPIFFE CLIENT AUTHENTICATION FAILURE
    # =========================================================

    except SpiffeOAuthError as exc:

        clear_session(
            request
        )


        auth_trace(request,
            "SPIFFE OAuth client "
            "authentication failed: "
            f"{exc}"
        )


        return RedirectResponse(
            "/auth/error?"
            + urlencode(
                {
                    "message":
                        (
                            "Secure workload client "
                            "authentication failed"
                        )
                }
            ),
            status_code=302,
        )


    # =========================================================
    # AUTHLIB STATE VALIDATION
    # =========================================================

    except MismatchingStateError:

        clear_session(
            request
        )


        return RedirectResponse(
            "/auth/error?"
            "message=OIDC+state+validation+failed",
            status_code=302,
        )


    # =========================================================
    # STANDARD OIDC FAILURE
    # =========================================================

    except OAuthError as exc:

        clear_session(
            request
        )


        message = (
            exc.description
            or exc.error
            or "OIDC authentication failed"
        )


        return RedirectResponse(
            "/auth/error?"
            + urlencode(
                {
                    "message":
                        message
                }
            ),
            status_code=302,
        )


    # =========================================================
    # APPLICATION AUTHORIZATION FAILURE
    # =========================================================

    except HTTPException as exc:

        clear_session(
            request
        )


        return RedirectResponse(
            "/auth/error?"
            + urlencode(
                {
                    "message":
                        str(
                            exc.detail
                        )
                }
            ),
            status_code=302,
        )


    # =========================================================
    # UNEXPECTED FAILURE
    # =========================================================

    except Exception as exc:

        clear_session(
            request
        )


        print(
            "OIDC callback failed: "
            f"{exc}",
            flush=True,
        )


        return RedirectResponse(
            "/auth/error?"
            "message=Authentication+failed",
            status_code=302,
        )


@app.get("/oidc/callback", name="oidc_callback")
async def pingam_callback(request: Request):
    return await process_oidc_callback(
        request,
        callback_industry=selected_industry(request),
    )


@app.get("/oidc/callback/banking")
async def keycloak_banking_callback(request: Request):
    return await process_oidc_callback(
        request,
        callback_industry="banking",
    )


@app.get("/oidc/callback/hospitality")
async def keycloak_hospitality_callback(request: Request):
    return await process_oidc_callback(
        request,
        callback_industry="hospitality",
    )


@app.get("/logout")
async def logout(
    request: Request,
):

    provider = str(
        request.session.get(
            "iam_provider",
            settings.iam_provider,
        )
    ).strip().lower()

    industry = str(
        request.session.get(
            "industry",
            request.session.get(
                "selectedIndustry",
                "hospitality",
            ),
        )
    ).strip().lower()


    #
    # Determine Keycloak client before
    # destroying the local session.
    #
    keycloak_client_id = None

    if provider == "keycloak":

        if industry == "banking":

            keycloak_client_id = (
                settings
                .keycloak_banking_client_id
            )

        elif industry == "hospitality":

            keycloak_client_id = (
                settings
                .keycloak_hospitality_client_id
            )


    #
    # Always terminate the local FastAPI session.
    #
    clear_session(
        request
    )


    # =====================================================
    # KEYCLOAK LOGOUT
    # =====================================================

    if (
        provider == "keycloak"
        and keycloak_client_id
    ):

        logout_endpoint = (
            f"{settings.keycloak_base_url}"
            f"/realms/"
            f"{settings.keycloak_realm}"
            f"/protocol/openid-connect/logout"
        )


        query = urlencode(
            {
                "client_id":
                    keycloak_client_id,

                "post_logout_redirect_uri":
                    settings
                    .post_logout_redirect_uri,
            }
        )


        return RedirectResponse(
            url=(
                f"{logout_endpoint}"
                f"?{query}"
            ),
            status_code=302,
        )


    # =====================================================
    # PINGAM / LOCAL FALLBACK
    # =====================================================

    #
    # Keep your existing PingAM logout URL here
    # if you already have one.
    #
    return RedirectResponse(
        url="/login",
        status_code=302,
    )


@app.get("/logged-out", response_class=HTMLResponse)
async def logged_out(request: Request):
    clear_session(request)
    return templates.TemplateResponse(
        request=request,
        name="logged_out.html",
        context={},
    )


@app.get("/auth/error", response_class=HTMLResponse)
async def auth_error(request: Request):
    message = request.query_params.get("message", "Authentication failed")
    return templates.TemplateResponse(
        request=request,
        name="auth_error.html",
        context={"message": message},
    )


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    claims = authenticated_claims(request)
    if claims is None:
        request.session["post_login_redirect"] = "/"
        return RedirectResponse("/login", status_code=302)

    user_context = request.session.get("user_context")
    if not isinstance(user_context, dict):
        try:
            user_context = build_user_context(
                claims,
                selected_industry(request),
            )
            request.session["user_context"] = user_context
        except PermissionError as exc:
            clear_session(request)
            return RedirectResponse(
                f"/auth/error?{urlencode({'message': str(exc)})}",
                status_code=302,
            )

    industry = normalize_industry(
        str(user_context.get("industry", selected_industry(request)))
    )

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "user": claims,
            "user_context": user_context,
            "industry": industry,
            "iam_provider": request.session.get("iam_provider"),
        },
    )


@app.get("/api/session")
async def session_details(request: Request):
    claims = require_claims(request)
    user_context = request.session.get("user_context")
    if not isinstance(user_context, dict):
        try:
            user_context = build_user_context(
                claims,
                selected_industry(request),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    return {
        "authenticated": True,
        "industry": user_context["industry"],
        "iamProvider": request.session.get("iam_provider"),
        "user": user_context,
    }


@app.post("/chat")
async def chat(request: Request):
    claims = authenticated_claims(request)
    if claims is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    user_context = request.session.get("user_context")
    if not isinstance(user_context, dict):
        raise HTTPException(
            status_code=401,
            detail="Authenticated user context is unavailable.",
        )

    payload = await request.json()
    question = str(payload.get("query", "")).strip()
    requested_customer = str(payload.get("requestedCustomer", "")).strip()
    if not question:
        raise HTTPException(status_code=400, detail="Query is required.")

    # Request-scoped PBAC attributes supplied by the authenticated UI.
    # These do not modify identity-provider claims or the permanent profile.
    purpose_of_use = normalize_request_purpose(
        payload.get("purposeOfUse", user_context.get("purposeOfUse"))
    )
    service_case_id = normalize_service_case_id(
        payload.get("serviceCaseId", user_context.get("caseAssignment"))
    )

    context = dict(user_context)
    context["purposeOfUse"] = purpose_of_use
    context["caseAssignment"] = service_case_id
    if requested_customer:
        context["customerName"] = requested_customer

    agent_trace.clear()
    while not TRACE_QUEUE.empty():
        TRACE_QUEUE.get()

    def trace_auth(message: str) -> None:
        agent_trace.append(message)
        TRACE_QUEUE.put(message)

    try:
        trace_auth("===== AGENT WORKLOAD ATTESTATION =====")
        trace_auth(
            f"[MCP] Enabled tools: {', '.join(context['allowedMcpTools'])}"
        )
        trace_auth(
            "[AGENT WORKLOAD IDENTITY] SPIFFE ID: "
            f"{context['expectedSpiffeId']}"
        )

        identity = await asyncio.to_thread(
            authenticate_agent_workload,
            context["expectedSpiffeId"],
            trace_auth,
        )
        context["authenticatedAgentSpiffeId"] = identity.spiffe_id
        context["agentSvidValidUntil"] = identity.valid_until

    except Exception as exc:
        trace_auth(f"[NHI AUTH FAILED] {exc}")
        raise HTTPException(
            status_code=500,
            detail=f"SPIFFE DEBUG: {exc}",
        ) from exc

    return await asyncio.to_thread(run_agent, question, context)


@app.get("/stream")
async def stream(
    request: Request,
):
    """
    Server-Sent Events stream used by Trace UI.

    Flow:
      1. Replay authentication events stored in session.
      2. Switch to live TRACE_QUEUE events.
      3. Send periodic SSE keepalive comments.
      4. Stop cleanly when browser disconnects.
    """

    #
    # Trace UI is available only after authentication.
    #
    if not request.session.get(
        "authenticated"
    ):

        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )


    async def event_generator():

        pid = os.getpid()

        print(
            f"[STREAM PID={pid}] Connected",
            flush=True,
        )

        try:

            # =====================================================
            # 1. REPLAY AUTHENTICATION TRACE
            # =====================================================

            auth_events = list(
                request.session.get(
                    "auth_trace",
                    [],
                )
            )

            if auth_events:

                print(
                    f"[STREAM PID={pid}] "
                    f"Replaying {len(auth_events)} "
                    f"authentication events",
                    flush=True,
                )

                for message in auth_events:

                    if await request.is_disconnected():

                        print(
                            f"[STREAM PID={pid}] "
                            "Disconnected during auth replay",
                            flush=True,
                        )

                        return

                    message = str(
                        message
                    )

                    lines = (
                        message.splitlines()
                        or [""]
                    )

                    for line in lines:

                        yield (
                            f"data: {line}\n"
                        )

                    yield "\n"

                    await asyncio.sleep(0)


            # =====================================================
            # 2. SEPARATOR
            # =====================================================

            if auth_events:

                yield (
                    "data: "
                    "========================================"
                    "\n\n"
                )

                yield (
                    "data: "
                    "===== AGENT RUNTIME SECURITY FLOW ====="
                    "\n\n"
                )

                yield (
                    "data: "
                    "========================================"
                    "\n\n"
                )


            # =====================================================
            # 3. LIVE TRACE FLOW
            # =====================================================

            last_keepalive = time.monotonic()

            while True:

                # -------------------------------------------------
                # Check browser connection
                # -------------------------------------------------

                if await request.is_disconnected():

                    print(
                        f"[STREAM PID={pid}] Disconnected",
                        flush=True,
                    )

                    return


                # -------------------------------------------------
                # Queue has data
                # -------------------------------------------------

                if not TRACE_QUEUE.empty():

                    try:

                        item = (
                            TRACE_QUEUE.get_nowait()
                        )

                    except queue.Empty:

                        #
                        # Race condition:
                        # another consumer may have taken
                        # the item between empty() and get().
                        #
                        await asyncio.sleep(
                            0.10
                        )

                        continue


                    try:

                        if isinstance(
                            item,
                            str,
                        ):

                            message = item

                        else:

                            message = json.dumps(
                                item,
                                default=str,
                            )


                        print(
                            f"[STREAM PID={pid}] "
                            f"Sending={message}",
                            flush=True,
                        )


                        lines = (
                            message.splitlines()
                            or [""]
                        )

                        for line in lines:

                            yield (
                                f"data: {line}\n"
                            )

                        yield "\n"


                    finally:

                        try:

                            TRACE_QUEUE.task_done()

                        except (
                            AttributeError,
                            ValueError,
                        ):

                            pass


                    #
                    # Reset keepalive after real data.
                    #
                    last_keepalive = (
                        time.monotonic()
                    )

                    continue


                # -------------------------------------------------
                # Queue currently empty
                # -------------------------------------------------

                now = time.monotonic()

                if (
                    now - last_keepalive
                    >= 15
                ):

                    #
                    # SSE comment.
                    #
                    # Browser EventSource ignores this,
                    # but it keeps the HTTP connection alive.
                    #
                    yield ": keepalive\n\n"

                    last_keepalive = now


                #
                # Yield control back to FastAPI.
                #
                await asyncio.sleep(
                    0.25
                )


        # =========================================================
        # NORMAL SSE CANCELLATION
        # =========================================================

        except asyncio.CancelledError:

            print(
                f"[STREAM PID={pid}] "
                "SSE connection cancelled",
                flush=True,
            )

            return


        # =========================================================
        # UNEXPECTED STREAM FAILURE
        # =========================================================

        except Exception as exc:

            print(
                f"[STREAM PID={pid}] "
                f"Unexpected stream error: "
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )

            return


        finally:

            print(
                f"[STREAM PID={pid}] "
                "Connection closed",
                flush=True,
            )


    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":
                "no-cache",

            "Connection":
                "keep-alive",

            #
            # Prevent reverse-proxy buffering
            # if a proxy is introduced later.
            #
            "X-Accel-Buffering":
                "no",
        },
    )

@app.post("/trace/clear")
async def clear_trace_history(
    request: Request,
):

    if authenticated_claims(
        request
    ) is None:

        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )


    request.session.pop(
        "auth_trace",
        None,
    )


    return {
        "status":
            "cleared"
    }


    return {
        "status": "cleared"
    }


@app.get(
    "/trace-ui",
    response_class=HTMLResponse,
)
async def trace_ui(
    request: Request,
):

    if authenticated_claims(
        request
    ) is None:

        request.session[
            "post_login_redirect"
        ] = "/trace-ui"

        return RedirectResponse(
            "/login",
            status_code=302,
        )


    html = """
<!DOCTYPE html>
<html lang="en">

<head>

<meta charset="UTF-8">

<meta
    name="viewport"
    content="width=device-width, initial-scale=1.0"
>

<title>
Agent Audit Console
</title>

<style>

* {
    box-sizing: border-box;
}

html,
body {
    margin: 0;
    padding: 0;

    width: 100%;
    height: 100%;

    background: #111111;
    color: #00ff66;

    font-family:
        Consolas,
        "Courier New",
        monospace;
}


body {
    display: flex;
    flex-direction: column;
}


/* =========================================================
   HEADER / TOOLBAR
   ========================================================= */

.trace-header {

    position: sticky;
    top: 0;

    z-index: 100;

    display: flex;

    align-items: center;
    justify-content: space-between;

    gap: 20px;

    width: 100%;

    padding:
        12px 18px;

    background:
        #111111;

    border-bottom:
        1px solid #24452f;

    box-shadow:
        0 2px 8px
        rgba(0, 0, 0, 0.35);
}


.trace-title {

    color:
        #00ff66;

    font-size:
        22px;

    font-weight:
        bold;

    letter-spacing:
        0.5px;
}


.trace-title span {

    color:
        #8affb0;

    font-size:
        16px;

    font-weight:
        normal;

    margin-left:
        10px;
}


/* =========================================================
   TOOLBAR
   ========================================================= */

.trace-toolbar {

    display: flex;

    align-items: center;

    gap: 8px;
}


.trace-btn {

    padding:
        7px 13px;

    border:
        1px solid #00ff66;

    border-radius:
        5px;

    background:
        #111111;

    color:
        #00ff66;

    font-family:
        Consolas,
        monospace;

    font-size:
        16px;

    cursor:
        pointer;

    transition:
        background 0.15s ease,
        color 0.15s ease;
}


.trace-btn:hover {

    background:
        #00ff66;

    color:
        #111111;
}


.trace-btn-reset {

    border-color:
        #ff4444;

    color:
        #ff6666;
}


.trace-btn-reset:hover {

    background:
        #ff4444;

    color:
        #ffffff;
}


/* =========================================================
   CONNECTION STATUS
   ========================================================= */

.connection-status {

    display:
        inline-flex;

    align-items:
        center;

    gap:
        5px;

    margin-left:
        10px;

    color:
        #8affb0;

    font-size:
        15px;
}


.status-dot {

    width:
        7px;

    height:
        7px;

    border-radius:
        50%;

    background:
        #ffaa00;
}


.status-dot.connected {

    background:
        #00ff66;

    box-shadow:
        0 0 6px
        rgba(0,255,102,0.7);
}


.status-dot.error {

    background:
        #ff3333;
}


/* =========================================================
   TRACE
   ========================================================= */

#trace {
    flex: 1;
    width: 100%;
    padding: 20px;
    overflow-y: auto;
    white-space: pre-wrap;
    word-wrap: break-word;

    font-size: 22px;
    line-height: 1.6;
}


.trace-line {

    min-height:
        18px;
}


/* Main step headers */

.trace-step {
    margin-top: 14px;
    margin-bottom: 5px;
    color: #ff3333;

    font-size: 25px;
    font-weight: bold;
}


/* Authentication success */

.trace-auth-success {

    color:
        #ff4444;

    font-weight:
        bold;
}


/* Description markers */

.trace-description-marker {

    color:
        #00ff66;

    font-weight:
        bold;
}


/* Description body */

.trace-description {

    padding-left:
        20px;

    color:
        #ffff66;
}


/* Normal terminal content */

.trace-normal {

    color:
        #00ff66;
}


/* Warning/status */

.trace-warning {

    color:
        #ffaa00;
}


/* Error */

.trace-error {

    color:
        #ff4444;

    font-weight:
        bold;
}


/* Divider */

.trace-divider {

    color:
        #4d8a62;
}


/* =========================================================
   MOBILE
   ========================================================= */

@media (
    max-width: 700px
) {

    .trace-header {

        flex-direction:
            column;

        align-items:
            flex-start;
    }


    .trace-toolbar {

        width:
            100%;
    }


    .trace-btn {

        flex:
            1;
    }

}

</style>

</head>


<body>


<div class="trace-header">

    <div class="trace-title">

        Agent Audit Console

        <span>
            Zero Trust Runtime Security Trace
        </span>

        <span class="connection-status">

            <span
                id="statusDot"
                class="status-dot">
            </span>

            <span id="statusText">
                Connecting...
            </span>

        </span>

    </div>


    <div class="trace-toolbar">

        <button
            type="button"
            class="trace-btn"
            onclick="clearTraceScreen()">
            Clear Screen
        </button>

        <button
            type="button"
            class="trace-btn trace-btn-reset"
            onclick="clearTraceHistory()">
            Clear Trace
        </button>

    </div>

</div>


<div id="trace">
Waiting for trace...
</div>


<script>

"use strict";


const traceContainer =
    document.getElementById(
        "trace"
    );


const statusDot =
    document.getElementById(
        "statusDot"
    );


const statusText =
    document.getElementById(
        "statusText"
    );


let eventSource = null;

let inDescriptionBlock = false;


/* =========================================================
   CONNECTION STATUS
   ========================================================= */

function setConnectionStatus(
    status
) {

    statusDot.className =
        "status-dot";


    if (
        status === "connected"
    ) {

        statusDot.classList.add(
            "connected"
        );

        statusText.textContent =
            "Live";

        return;
    }


    if (
        status === "error"
    ) {

        statusDot.classList.add(
            "error"
        );

        statusText.textContent =
            "Reconnecting...";

        return;
    }


    statusText.textContent =
        "Connecting...";
}


/* =========================================================
   TRACE LINE CLASSIFICATION
   ========================================================= */

function getTraceClass(
    message
) {

    if (
        message.includes(
            "---- Description ----"
        )
    ) {

        inDescriptionBlock =
            true;

        return (
            "trace-description-marker"
        );
    }


    if (
        message.includes(
            "---- End ----"
        )
    ) {

        inDescriptionBlock =
            false;

        return (
            "trace-description-marker"
        );
    }


    if (
        inDescriptionBlock
    ) {

        return (
            "trace-description"
        );
    }


    if (
        message.includes(
            "[STEP"
        )
    ) {

        return (
            "trace-step"
        );
    }


    if (
        message.includes(
            "[NHI AUTH SUCCESS]"
        )
        ||
        message.includes(
            "[HUMAN AUTH SUCCESS]"
        )
        ||
        message.includes(
            "[SPIFFE AUTH SUCCESS]"
        )
        ||
        message.includes(
            "[WORKLOAD AUTH SUCCESS]"
        )
        ||
        message.includes(
            "[IDENTITY BINDING COMPLETE]"
        )
    ) {

        return (
            "trace-auth-success"
        );
    }


    if (
        message.includes(
            "EVALUATING"
        )
    ) {

        return (
            "trace-auth-success"
        );
    }


    if (
        message.includes(
            "[WARN"
        )
        ||
        message.includes(
            "WARNING"
        )
    ) {

        return (
            "trace-warning"
        );
    }


    if (
        message.includes(
            "[ERROR"
        )
        ||
        message.includes(
            "FAILED"
        )
        ||
        message.includes(
            "DENY"
        )
    ) {

        return (
            "trace-error"
        );
    }


    if (
        message.includes(
            "====="
        )
        ||
        message.includes(
            "-----"
        )
    ) {

        return (
            "trace-divider"
        );
    }


    return (
        "trace-normal"
    );
}


/* =========================================================
   RENDER ONE TRACE LINE
   ========================================================= */

function renderTraceLine(
    message
) {

    if (
        traceContainer.innerText.trim()
        === "Waiting for trace..."
    ) {

        traceContainer.innerHTML =
            "";
    }


    const line =
        document.createElement(
            "div"
        );


    line.classList.add(
        "trace-line"
    );


    line.classList.add(
        getTraceClass(
            message
        )
    );


    line.textContent =
        message;


    traceContainer.appendChild(
        line
    );


    traceContainer.scrollTop =
        traceContainer.scrollHeight;
}


/* =========================================================
   START SSE STREAM
   ========================================================= */

function startTraceStream() {

    if (
        eventSource
    ) {

        eventSource.close();

        eventSource =
            null;
    }


    setConnectionStatus(
        "connecting"
    );


    eventSource =
        new EventSource(
            "/stream"
        );


    eventSource.onopen =
        function() {

            setConnectionStatus(
                "connected"
            );

        };


    eventSource.onmessage =
        function(event) {

            renderTraceLine(
                event.data
            );

        };


    eventSource.onerror =
        function(error) {

            console.log(
                "Trace EventSource error",
                error
            );


            setConnectionStatus(
                "error"
            );

            /*
             * EventSource automatically
             * attempts reconnection.
             */

        };

}


/* =========================================================
   CLEAR SCREEN ONLY
   ========================================================= */

function clearTraceScreen() {

    traceContainer.innerHTML =
        "";


    inDescriptionBlock =
        false;


    const message =
        document.createElement(
            "div"
        );


    message.className =
        "trace-line trace-normal";


    message.textContent =
        "Trace screen cleared. "
        + "Waiting for new events...";


    traceContainer.appendChild(
        message
    );

}


/* =========================================================
   CLEAR SERVER-SIDE TRACE HISTORY
   ========================================================= */

async function clearTraceHistory() {

    try {

        /*
         * Stop the current stream first.
         *
         * This prevents old data from arriving
         * while the session trace is being cleared.
         */

        if (
            eventSource
        ) {

            eventSource.close();

            eventSource =
                null;
        }


        setConnectionStatus(
            "connecting"
        );


        const response =
            await fetch(
                "/trace/clear",
                {

                    method:
                        "POST",

                    credentials:
                        "same-origin",

                    headers: {

                        "Accept":
                            "application/json"

                    }

                }
            );


        if (
            !response.ok
        ) {

            throw new Error(
                "Unable to clear "
                + "trace history."
            );

        }


        traceContainer.innerHTML =
            "";


        inDescriptionBlock =
            false;


        const message =
            document.createElement(
                "div"
            );


        message.className =
            "trace-line trace-normal";


        message.textContent =
            "Trace history cleared. "
            + "Waiting for new security events...";


        traceContainer.appendChild(
            message
        );


        /*
         * Reconnect after the stored
         * authentication history has
         * been removed.
         */

        startTraceStream();


    }

    catch (
        error
    ) {

        console.error(
            "Trace clear failed",
            error
        );


        const message =
            document.createElement(
                "div"
            );


        message.className =
            "trace-line trace-error";


        message.textContent =
            "Unable to clear trace history.";


        traceContainer.appendChild(
            message
        );


        /*
         * Restore stream if clear operation
         * failed.
         */

        startTraceStream();

    }

}


/* =========================================================
   CLEANUP WHEN TRACE WINDOW CLOSES
   ========================================================= */

window.addEventListener(
    "beforeunload",
    function() {

        if (
            eventSource
        ) {

            eventSource.close();

        }

    }
);


/* =========================================================
   INITIALIZE
   ========================================================= */

startTraceStream();

</script>


</body>
</html>
"""

    return HTMLResponse(
        html
    )


@app.exception_handler(HTTPException)
async def handle_http_error(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail},
    )
