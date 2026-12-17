"""SPIFFE JWT-SVID client authentication helpers for Keycloak.

This module intentionally performs the Keycloak token request explicitly because
Authlib does not provide a built-in ``jwt-spiffe`` token endpoint authentication
method. It does not log JWT-SVIDs or OAuth tokens.
"""

from __future__ import annotations

import asyncio
import base64
import json
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Mapping

import httpx

JWT_SPIFFE_ASSERTION_TYPE = (
    "urn:ietf:params:oauth:client-assertion-type:jwt-spiffe"
)


class SpiffeOAuthError(RuntimeError):
    """Raised when SPIFFE client authentication or token exchange fails."""


@dataclass(frozen=True)
class SpiffeClientConfig:
    industry: str
    client_id: str
    spiffe_id: str
    redirect_uri: str


def _decode_jwt_part(token: str, index: int) -> dict[str, Any]:
    parts = str(token or "").split(".")
    if len(parts) != 3:
        raise SpiffeOAuthError("SPIRE returned an invalid JWT-SVID.")

    encoded = parts[index] + ("=" * (-len(parts[index]) % 4))
    try:
        value = json.loads(
            base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8")
        )
    except Exception as exc:
        raise SpiffeOAuthError("Unable to decode the JWT-SVID.") from exc

    if not isinstance(value, dict):
        raise SpiffeOAuthError("Unexpected JWT-SVID structure.")
    return value


def _extract_single_jwt(output: str) -> str:
    candidates: list[str] = []
    for raw in str(output or "").replace("\n", " ").split():
        candidate = raw.strip(" \t\r\n\"',")
        if candidate.count(".") == 2:
            candidates.append(candidate)

    unique = list(dict.fromkeys(candidates))
    if len(unique) != 1:
        raise SpiffeOAuthError(
            "Expected exactly one JWT-SVID in the SPIRE Agent response."
        )
    return unique[0]


def validate_jwt_svid(
    assertion: str,
    *,
    expected_spiffe_id: str,
    expected_audience: str,
    maximum_lifetime_seconds: int = 900,
) -> None:
    header = _decode_jwt_part(assertion, 0)
    claims = _decode_jwt_part(assertion, 1)

    algorithm = str(header.get("alg", ""))
    if algorithm not in {"ES256", "ES384", "RS256"}:
        raise SpiffeOAuthError(
            f"Unexpected JWT-SVID signing algorithm: {algorithm or 'missing'}"
        )

    if str(claims.get("sub", "")) != expected_spiffe_id:
        raise SpiffeOAuthError("SPIRE returned the wrong workload identity.")

    audience = claims.get("aud")
    audiences = [audience] if isinstance(audience, str) else audience
    if not isinstance(audiences, list) or [str(v) for v in audiences] != [
        expected_audience
    ]:
        raise SpiffeOAuthError(
            "JWT-SVID audience does not exactly match the Keycloak realm issuer."
        )

    now = int(time.time())
    try:
        issued_at = int(claims.get("iat", 0))
        expires_at = int(claims.get("exp", 0))
    except (TypeError, ValueError) as exc:
        raise SpiffeOAuthError("JWT-SVID has invalid time claims.") from exc

    if issued_at <= 0 or expires_at <= now:
        raise SpiffeOAuthError("SPIRE returned an expired or malformed JWT-SVID.")
    if expires_at <= issued_at:
        raise SpiffeOAuthError("JWT-SVID expiration precedes issuance.")
    if expires_at - issued_at > maximum_lifetime_seconds:
        raise SpiffeOAuthError("JWT-SVID lifetime exceeds the configured limit.")


def fetch_jwt_svid_sync(
    *,
    spire_agent_binary: str,
    workload_api_socket: str,
    audience: str,
    spiffe_id: str,
    timeout_seconds: float = 10.0,
) -> str:
    command = [
        spire_agent_binary,
        "api",
        "fetch",
        "jwt",
        "-socketPath",
        workload_api_socket,
        "-audience",
        audience,
        "-spiffeID",
        spiffe_id,
    ]

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SpiffeOAuthError(
            "Timed out while requesting a JWT-SVID from SPIRE."
        ) from exc
    except OSError as exc:
        raise SpiffeOAuthError("Unable to execute the SPIRE Agent.") from exc

    if completed.returncode != 0:
        # Avoid returning stdout because it may contain a credential.
        detail = completed.stderr.strip() or "SPIRE JWT-SVID request failed."
        raise SpiffeOAuthError(detail)

    assertion = _extract_single_jwt(completed.stdout)
    validate_jwt_svid(
        assertion,
        expected_spiffe_id=spiffe_id,
        expected_audience=audience,
    )
    return assertion


async def fetch_jwt_svid(**kwargs: Any) -> str:
    return await asyncio.to_thread(fetch_jwt_svid_sync, **kwargs)


async def exchange_authorization_code(
    *,
    token_endpoint: str,
    code: str,
    client: SpiffeClientConfig,
    client_assertion: str,
    code_verifier: str | None = None,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client.client_id,
        "redirect_uri": client.redirect_uri,
        "client_assertion_type": JWT_SPIFFE_ASSERTION_TYPE,
        "client_assertion": client_assertion,
    }
    if code_verifier:
        form["code_verifier"] = code_verifier

    async with httpx.AsyncClient(timeout=timeout_seconds) as http_client:
        response = await http_client.post(
            token_endpoint,
            data=form,
            headers={"Accept": "application/json"},
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise SpiffeOAuthError(
            f"Keycloak token endpoint returned non-JSON HTTP {response.status_code}."
        ) from exc

    if response.status_code != 200 or not isinstance(payload, dict):
        error = payload.get("error", "token_exchange_failed") if isinstance(payload, dict) else "token_exchange_failed"
        description = payload.get("error_description", "") if isinstance(payload, dict) else ""
        message = f"Keycloak token exchange failed: {error}"
        if description:
            message += f" - {description}"
        raise SpiffeOAuthError(message)

    if not payload.get("access_token"):
        raise SpiffeOAuthError("Keycloak token response has no access token.")
    return payload


async def fetch_userinfo(
    *,
    userinfo_endpoint: str,
    token: Mapping[str, Any],
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    access_token = str(token.get("access_token", ""))
    if not access_token:
        raise SpiffeOAuthError("Keycloak did not return an access token.")

    async with httpx.AsyncClient(timeout=timeout_seconds) as http_client:
        response = await http_client.get(
            userinfo_endpoint,
            headers={"Authorization": f"Bearer {access_token}"},
        )

    try:
        claims = response.json()
    except ValueError as exc:
        raise SpiffeOAuthError(
            f"Keycloak UserInfo returned non-JSON HTTP {response.status_code}."
        ) from exc

    if response.status_code != 200 or not isinstance(claims, dict):
        raise SpiffeOAuthError("Unable to retrieve Keycloak UserInfo.")
    return claims
