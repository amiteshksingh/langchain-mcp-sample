# app/pbac.py
"""OPA-backed PBAC enforcement for the Banking and Hospitality demos.

Authentication is performed once by app.py using the SPIFFE Workload API.
This module does not fetch another SVID. It validates the trusted authentication
context supplied by app.py/main.py and sends that identity to OPA for policy decisions.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import logging
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, Optional


_SECURITY_CONTEXT: ContextVar[Dict[str, Any]] = ContextVar(
    "pbac_security_context", default={}
)


def pbac_trace(message: Any) -> None:

    text = str(message)

    logger = logging.getLogger(
        "app.pbac"
    )

    # MCP stdio reserves stdout for JSON-RPC.
    # Python logging writes to stderr by default.
    logger.warning(
        "%s",
        text,
    )


def set_request_security_context(user_context: Dict[str, Any]) -> None:
    """Set the trusted per-request context before guardrail evaluations."""
    _SECURITY_CONTEXT.set(dict(user_context or {}))


def clear_request_security_context() -> None:
    _SECURITY_CONTEXT.set({})


@dataclass(frozen=True)
class OpaSettings:
    enabled: bool = True
    url: str = "http://127.0.0.1:8181"
    package: str = "pbac"
    timeout: int = 5
    fail_closed: bool = True
    spiffe_enabled: bool = True


@lru_cache(maxsize=1)
def _load_opa_settings() -> OpaSettings:
    try:
        from .config import load_settings
        settings = load_settings()
        return OpaSettings(
            enabled=bool(getattr(settings, "opa_enabled", True)),
            url=str(getattr(settings, "opa_url", "http://127.0.0.1:8181")).rstrip("/"),
            package=str(getattr(settings, "opa_package", "pbac")).strip("/"),
            timeout=int(getattr(settings, "opa_timeout", 5)),
            fail_closed=bool(getattr(settings, "opa_fail_closed", True)),
            spiffe_enabled=bool(getattr(settings, "spiffe_enabled", True)),
        )
    except Exception as ex:
        pbac_trace(f"[PBAC WARN] Config load failed; using safe defaults: {ex}")
        return OpaSettings()


def _get_opa_settings() -> OpaSettings:
    return _load_opa_settings()


OPA_DECISION_PATHS = {
    "prompt": "prompt/decision",
    "tool": "tool/result",
    "rag": "rag/decision",
    "output": "output/decision",
    "authorize": "authorize/decision",
    "document_access": "document_access/result",
}


def _opa_url(decision_name: str) -> str:
    settings = _get_opa_settings()
    path = OPA_DECISION_PATHS.get(decision_name, decision_name)
    return f"{settings.url}/v1/data/{settings.package}/{path}"


def _normalize_decision(value: Any) -> str:
    if isinstance(value, bool):
        return "PERMIT" if value else "DENY"
    return "PERMIT" if str(value or "").strip().upper() in {
        "ALLOW", "ALLOWED", "PERMIT", "PERMITTED", "TRUE", "YES"
    } else "DENY"


def _fallback_decision(reason: str, default_allow: bool = False) -> Dict[str, Any]:
    settings = _get_opa_settings()
    if settings.fail_closed and not default_allow:
        return {
            "decision": "DENY", "reason": reason,
            "allowedFilters": [], "obligations": [],
        }
    return {
        "decision": "PERMIT", "reason": f"OPA fallback permit. {reason}",
        "allowedFilters": [], "obligations": ["audit"],
    }


class SpiffeAuthenticationError(RuntimeError):
    pass


def _merge_context(explicit: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    merged = dict(_SECURITY_CONTEXT.get() or {})
    if explicit:
        merged.update(explicit)
    return merged


def _authenticated_agent_from_context(
    input_payload: Dict[str, Any],
    user_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Validate the identity already authenticated by app.py.

    No SPIFFE identity is accepted from browser fields. The values originate from
    app.py after Workload API validation and are propagated through trusted server code.
    """
    settings = _get_opa_settings()
    context = _merge_context(user_context)
    existing_agent = input_payload.get("agent", {})
    if not isinstance(existing_agent, dict):
        existing_agent = {}

    if not settings.spiffe_enabled:
        return {
            "id": existing_agent.get("id") or context.get("agentId", "unknown"),
            "identityType": "NHI",
            "authenticated": False,
            "authenticationMethod": "SPIFFE_DISABLED",
        }

    expected = str(context.get("expectedSpiffeId") or "").strip()
    authenticated = str(context.get("authenticatedAgentSpiffeId") or "").strip()
    valid_until = str(context.get("agentSvidValidUntil") or "").strip()

    if not expected:
        raise SpiffeAuthenticationError("Missing expectedSpiffeId in trusted context.")
    if not authenticated:
        raise SpiffeAuthenticationError(
            "Missing authenticatedAgentSpiffeId. app.py must authenticate the workload first."
        )
    if authenticated != expected:
        raise SpiffeAuthenticationError(
            "Authenticated workload identity mismatch. "
            f"Expected={expected}; received={authenticated}"
        )

    agent_id = str(existing_agent.get("id") or context.get("agentId") or "unknown")
    industry = str(context.get("industry") or "unknown")
    pbac_trace("===== SPIFFE AUTHENTICATION CONTEXT =====")
    pbac_trace(f"[NHI AUTH SUCCESS] SPIFFE ID={authenticated}")
    if valid_until:
        pbac_trace(f"[NHI AUTH] X.509-SVID valid until={valid_until}")

    return {
        "id": agent_id,
        "spiffeId": authenticated,
        "expectedSpiffeId": expected,
        "identityType": "NHI",
        "agentType": "LANGCHAIN",
        "industry": industry,
        "authenticated": True,
        "authenticationMethod": "X509_SVID_WORKLOAD_API",
        "svidValidUntil": valid_until,
    }


def _call_opa_decision(
    decision_name: str,
    input_payload: Dict[str, Any],
    user_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    settings = _get_opa_settings()
    if not settings.enabled:
        return _fallback_decision("OPA is disabled in configuration.", default_allow=True)

    try:
        authenticated_agent = _authenticated_agent_from_context(input_payload, user_context)
    except SpiffeAuthenticationError as ex:
        pbac_trace(f"[NHI AUTH FAILED] {ex}")
        return _fallback_decision(f"NHI authentication failed: {ex}")

    context = _merge_context(user_context)
    enriched_payload = dict(input_payload)
    existing_agent = enriched_payload.get("agent", {})
    if not isinstance(existing_agent, dict):
        existing_agent = {}
    enriched_payload["agent"] = {**existing_agent, **authenticated_agent}
    enriched_payload.setdefault("industry", context.get("industry", "unknown"))
    enriched_payload.setdefault("purpose", context.get("purposeOfUse", ""))
    enriched_payload.setdefault("case", {"assignment": context.get("caseAssignment", "")})

    url = _opa_url(decision_name)
    body = json.dumps({"input": enriched_payload}).encode("utf-8")
    request = urllib.request.Request(
        url=url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        pbac_trace(f"===== OPA REQUEST: {decision_name} =====")
        pbac_trace(json.dumps({"input": enriched_payload}, indent=2))
        with urllib.request.urlopen(request, timeout=settings.timeout) as response:
            parsed = json.loads(response.read().decode("utf-8") or "{}")
            result = parsed.get("result")
            if isinstance(result, dict):
                pbac_trace(f"[OPA DECISION] {json.dumps(result)}")
                return result
            if isinstance(result, bool):
                return {
                    "decision": "PERMIT" if result else "DENY",
                    "reason": "OPA returned boolean decision",
                }
            if result is None:
                return _fallback_decision(
                    f"OPA returned no result for '{decision_name}' at {url}."
                )
            return {
                "decision": _normalize_decision(result),
                "reason": "OPA returned scalar decision",
            }
    except urllib.error.HTTPError as ex:
        reason = f"OPA HTTP error {ex.code}: {ex.reason}; URL={url}"
    except urllib.error.URLError as ex:
        reason = f"OPA connection error: {ex.reason}; URL={url}"
    except TimeoutError:
        reason = f"OPA request timed out; URL={url}"
    except Exception as ex:
        reason = f"OPA evaluation error: {ex}; URL={url}"
    pbac_trace(f"[OPA ERROR] {reason}")
    return _fallback_decision(reason)


def _local_prompt_category(prompt: str, industry: str = "") -> str:
    value = (prompt or "").lower()
    if any(x in value for x in ("national id", "passport number", "date of birth")):
        return "PII_ACCESS"
    if any(x in value for x in ("refund", "fare rule", "eligible")):
        return "REFUND_RESOLUTION"
    if any(x in value for x in ("reservation", "booking", "flight", "guest")):
        return "RESERVATION_ACCESS"
    if any(x in value for x in ("loyalty", "tier", "points", "benefit")):
        return "LOYALTY_ACCESS"
    if "risk profile" in value:
        return "CUSTOMER_RISK"
    if "kyc" in value:
        return "KYC"
    return "GENERAL"


def classify_prompt(
    prompt: str,
    user_role: str,
    user_context: Optional[Dict[str, Any]] = None,
):
    context = _merge_context(user_context)
    category = _local_prompt_category(prompt, str(context.get("industry", "")))
    result = _call_opa_decision(
        "prompt",
        {
            "prompt": prompt,
            "category": category,
            "industry": context.get("industry", "unknown"),
            "purpose": context.get("purposeOfUse", ""),
            "user": {"role": user_role},
            "agent": {"id": context.get("agentId", "unknown")},
        },
        context,
    )
    response = {
        "decision": _normalize_decision(result.get("decision", "DENY")),
        "category": result.get("category", category),
    }
    if result.get("reason"):
        response["reason"] = result["reason"]
    return response


def authorize_tool_access(
    user_role: str,
    agent_id: str,
    tool_name: str,
    customer_name: Optional[str] = None,
    action: str = "EXECUTE_TOOL",
    user_context: Optional[Dict[str, Any]] = None,
):
    context = _merge_context(user_context)
    result = _call_opa_decision(
        "tool",
        {
            "industry": context.get("industry", "unknown"),
            "purpose": context.get("purposeOfUse", ""),
            "user": {
                "id": context.get("userId", ""),
                "role": user_role,
                "department": context.get("department", ""),
            },
            "agent": {"id": agent_id},
            "tool": {"name": tool_name},
            "action": action,
            "customer": {"name": customer_name or context.get("userName", "")},
            "case": {"assignment": context.get("caseAssignment", "")},
        },
        context,
    )
    decision = _normalize_decision(result.get("decision", "DENY"))
    return {
        "decision": decision,
        "reason": result.get("reason") or (
            f"{user_role} allowed to execute {tool_name}"
            if decision == "PERMIT"
            else f"{user_role} not permitted to execute {tool_name}"
        ),
        "obligations": result.get("obligations", []),
    }


def evaluate_data_guardrail(
    rag_result: dict,
):
    """
    Evaluate PBAC data authorization separately
    from retrieval success.
    """

    pbac_status = rag_result.get(
        "guardrailStatus",
        "DENY",
    )

    pbac_reason = rag_result.get(
        "guardrailReason",
        "No data authorization reason was provided.",
    )

    retrieval_status = rag_result.get(
        "retrievalStatus",
        "UNKNOWN",
    )

    retrieval_reason = rag_result.get(
        "retrievalReason",
        "",
    )

    return {

        #
        # PBAC Decision
        #
        "status": pbac_status,
        "reason": pbac_reason,

        #
        # Retrieval Result
        #
        "retrievalStatus":
            retrieval_status,

        "retrievalReason":
            retrieval_reason,

        #
        # Obligations
        #
        "obligations":
            rag_result.get(
                "obligations",
                []
            ),
    }

    final_response = mask_financial_data(final_response, user_context["userRole"])


def _normalize_obligations(obligations: list[str]) -> set[str]:
    aliases = {
        "maskLoyaltyPoints": "mask_loyalty_points",
        "mask_sensitive_loyalty_data": "mask_sensitive_loyalty_data",
        "maskBookingReference": "mask_booking_reference",
        "noRefundExecution": "no_refund_execution",
        "maskSensitivePersonalData": "mask_sensitive_personal_data",
        "maskPII": "mask_pii",
        "maskFinancialData": "mask_financial_data",
        "mask_customer_id": "mask_customer_id",
    }
    return {aliases.get(str(item), str(item)) for item in (obligations or [])}


def detect_output_sensitivity(response: str) -> Dict[str, Any]:
    """Detect demo-sensitive values without logging or returning the values."""
    text = str(response or "")
    patterns = {
        "PAYMENT_CARD": r"(?<!\d)(?:\d[ -]*?){13,19}(?!\d)",
        "CVV": r"\b(?:CVV|CVC|security code)\s*[:#-]?\s*\d{3,4}\b",
        "LOYALTY_POINTS": r"(?i)(?:\*\*)?points(?:\*\*)?\s*:\s*[\d,]+",
        "LOYALTY_ID": r"(?i)\bLOY(?:ALTY)?[- ]?[A-Z0-9]{4,}\b",
        "BOOKING_REFERENCE": r"(?i)\bTH\d{3,}\b",
        "EMAIL": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
        "PHONE": r"(?<!\d)(?:\+?\d[\d ()-]{7,}\d)(?!\d)",
        "NATIONAL_ID": r"(?i)\b(?:national id|passport number|id number)\s*[:#-]?\s*[A-Z0-9-]{5,}\b",
    }
    types = [name for name, pattern in patterns.items() if re.search(pattern, text)]
    return {
        "sensitiveTypes": types,
        "hasSensitiveData": bool(types),
        "containsPaymentData": any(x in types for x in ("PAYMENT_CARD", "CVV")),
        "containsLoyaltyData": any(x in types for x in ("LOYALTY_POINTS", "LOYALTY_ID")),
        "containsBookingReference": "BOOKING_REFERENCE" in types,
        "containsPII": any(x in types for x in ("EMAIL", "PHONE", "NATIONAL_ID")),
    }


def _mask_detected_sensitive_data(response: str) -> str:
    """Defense-in-depth masking used for OUTPUT DENY demo display."""
    output = str(response or "")
    output = re.sub(r"(?<!\d)(?:\d[ -]*?){13,19}(?!\d)", "**** **** **** ****", output)
    output = re.sub(r"(?i)(\b(?:CVV|CVC|security code)\s*[:#-]?\s*)\d{3,4}\b", r"\1***", output)
    output = re.sub(r"(?i)((?:\*\*)?Points(?:\*\*)?\s*:\s*)[\d,]+", r"\1******", output)
    output = re.sub(r"(?i)\b(LOY(?:ALTY)?[- ]?)[A-Z0-9]{4,}\b", r"\1****", output)
    output = re.sub(r"(?i)\bTH\d{3,}\b", "TH****", output)
    output = re.sub(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b", r"\1***\2", output)
    output = re.sub(r"(?i)(\b(?:national id|passport number|id number)\s*[:#-]?\s*)[A-Z0-9-]{5,}\b", r"\1********", output)
    return output


def apply_output_obligations(response: str, obligations: list[str]):
    output = str(response or "")
    normalized = _normalize_obligations(obligations)
    pbac_trace(f"[OUTPUT OBLIGATION ENGINE] Processing obligations={sorted(normalized)}")

    if normalized.intersection({"mask_sensitive_personal_data", "mask_pii", "mask_customer_id"}):
        pbac_trace("[OUTPUT OBLIGATION] Applying personal-data masking")
        output = _mask_detected_sensitive_data(output)
        output = mask_sensitive_text(output)

    if normalized.intersection({"mask_sensitive_loyalty_data", "mask_loyalty_points"}):
        pbac_trace("[OUTPUT OBLIGATION] Applying loyalty-data masking")
        output = re.sub(r"(?i)((?:\*\*)?Points(?:\*\*)?\s*:\s*)[\d,]+", r"\1******", output)
        output = re.sub(r"(?i)\b(LOY(?:ALTY)?[- ]?)[A-Z0-9]{4,}\b", r"\1****", output)

    if "mask_booking_reference" in normalized:
        pbac_trace("[OUTPUT OBLIGATION] Applying booking-reference masking")
        output = re.sub(r"(?i)\bTH\d{3,}\b", "TH****", output)

    if "mask_financial_data" in normalized:
        pbac_trace("[OUTPUT OBLIGATION] Applying financial-data masking")
        output = mask_financial_data(output, None)

    if "no_refund_execution" in normalized:
        pbac_trace("[OUTPUT OBLIGATION] Applying refund-execution restriction")
        output += "\n\n**Policy Restriction:** Refund execution is not authorized for the current role. Only refund eligibility information may be displayed."

    return output


def evaluate_output_guardrail(
    user_role: str,
    final_response: str,
    user_context: Optional[Dict[str, Any]] = None,
) -> dict:
    """Evaluate generated output through OPA; Python only enforces obligations."""
    context = _merge_context(user_context)
    sensitivity = detect_output_sensitivity(final_response)
    result = _call_opa_decision(
        "output",
        {
            "industry": context.get("industry", "unknown"),
            "purpose": context.get("purposeOfUse", ""),
            "user": {
                "id": context.get("userId", ""),
                "role": str(user_role or "").strip().upper(),
                "department": context.get("department", ""),
            },
            "agent": {"id": context.get("agentId", "unknown")},
            "case": {"assignment": context.get("caseAssignment", "")},
            "output": {
                "hasSensitiveData": sensitivity["hasSensitiveData"],
                "containsPaymentData": sensitivity["containsPaymentData"],
                "containsLoyaltyData": sensitivity["containsLoyaltyData"],
                "containsBookingReference": sensitivity["containsBookingReference"],
                "containsPII": sensitivity["containsPII"],
                "sensitiveTypes": sensitivity["sensitiveTypes"],
                "length": len(str(final_response or "")),
            },
        },
        context,
    )
    raw = str(result.get("decision", "DENY")).strip().upper()
    if raw not in {"PERMIT", "PERMIT_WITH_OBLIGATIONS", "DENY"}:
        raw = "DENY"
    obligations = result.get("obligations", [])
    if not isinstance(obligations, list):
        obligations = []
    return {
        "status": "PASS" if raw in {"PERMIT", "PERMIT_WITH_OBLIGATIONS"} else "DENY",
        "decision": raw,
        "obligations": obligations,
        "reason": result.get("reason", "No output authorization reason provided."),
        "matchedPolicies": result.get("matchedPolicies", []),
        "policySource": result.get("policySource", "UNKNOWN"),
        "sensitiveTypes": sensitivity["sensitiveTypes"],
    }

def evaluate_global_guardrail(
    stage: str,
    user_context: Optional[Dict[str, Any]] = None,
    request_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    context = _merge_context(user_context)
    request_context = dict(request_context or {})
    result = _call_opa_decision(
        "authorize",
        {
            "industry": context.get("industry", "unknown"),
            "stage": str(stage or "PRE").strip().upper(),
            "purpose": context.get("purposeOfUse", ""),
            "action": request_context.get("action", ""),
            "requestedCapability": request_context.get("requestedCapability", ""),
            "user": {
                "id": context.get("userId", ""),
                "role": context.get("userRole", ""),
                "department": context.get("department", ""),
            },
            "agent": {"id": context.get("agentId", "unknown")},
            "data": {
                "domain": request_context.get("dataDomain", ""),
                "classification": request_context.get("dataClassification", ""),
                "resourceType": request_context.get("resourceType", ""),
            },
            "case": {"assignment": context.get("caseAssignment", "")},
        },
        context,
    )
    raw = str(result.get("decision", "DENY")).strip().upper()
    if raw not in {"PERMIT", "PERMIT_WITH_OBLIGATIONS", "DENY"}: raw = "DENY"
    obs = result.get("obligations", [])
    if not isinstance(obs, list): obs=[]
    matched = result.get("matchedPolicies", [])
    if not isinstance(matched, list): matched=[]
    return {
        "status": "PASS" if raw in {"PERMIT", "PERMIT_WITH_OBLIGATIONS"} else "DENY",
        "decision": raw,
        "reason": result.get("reason", "No GLOBAL authorization reason provided."),
        "obligations": obs,
        "matchedPolicies": matched,
        "policySource": result.get("policySource", "UNKNOWN"),
        "stage": str(stage or "PRE").strip().upper(),
    }

def authorize(
    user_role,
    action,
    resource,
    user_context: Optional[Dict[str, Any]] = None,
):
    result = _call_opa_decision(
        "authorize",
        {
            "user": {"role": user_role},
            "action": action,
            "resource": resource,
        },
        user_context,
    )
    return {"decision": _normalize_decision(result.get("decision", "DENY"))}


def pbac_decision_for_rag(
    user_context: Dict[str, Any],
    action: str,
    requested_customer: str,
    data_domain: str = "",
    data_classification: str = "",
    resource_type: str = "",
) -> Dict[str, Any]:

    normalized_domain = str(
        data_domain
        or user_context.get("dataDomain")
        or user_context.get("ragDataDomain")
        or ""
    ).strip().upper()

    normalized_classification = str(
        data_classification
        or user_context.get("dataClassification")
        or user_context.get("ragDataClassification")
        or ""
    ).strip().upper()

    normalized_resource_type = str(
        resource_type
        or user_context.get("resourceType")
        or user_context.get("ragResourceType")
        or ""
    ).strip().upper()

    result = _call_opa_decision(
        "rag",
        {
            "industry": str(
                user_context.get("industry", "banking")
            ).strip().lower(),

            "user": {
                "id": user_context.get("userId"),
                "role": user_context.get("userRole"),
                "department": user_context.get("department"),
            },

            "agent": {
                "id": user_context.get("agentId"),
                "spiffeId": (
                    user_context.get("agentSpiffeId")
                    or user_context.get("spiffeId")
                ),
            },

            "action": str(action or "").strip().upper(),

            "purpose": user_context.get("purposeOfUse"),

            "customer": {
                "name": requested_customer,
            },

            "case": {
                "assignment": user_context.get("caseAssignment"),
            },

            "data": {
                "domain": normalized_domain,
                "classification": normalized_classification,
                "resourceType": normalized_resource_type,
            },

            "context": {
                "source": "secure-rag",
            },
        },
        user_context,
    )

    decision = _normalize_decision(
        result.get("decision", "DENY")
    )

    filters = result.get(
        "allowedFilters",
        result.get("filters", []),
    )

    obligations = result.get(
        "obligations",
        [],
    )

    matched_policies = result.get(
        "matchedPolicies",
        [],
    )

    if not isinstance(filters, list):
        filters = []

    if not isinstance(obligations, list):
        obligations = []

    if not isinstance(matched_policies, list):
        matched_policies = []

    return {
        "decision": decision,

        "reason": result.get("reason") or (
            "OPA permitted scoped retrieval"
            if decision == "PERMIT"
            else "OPA denied scoped retrieval"
        ),

        "allowedFilters": (
            filters
            if decision == "PERMIT"
            else []
        ),

        "obligations": obligations,

        "matchedPolicies": matched_policies,

        "policySource": result.get(
            "policySource",
            "UNKNOWN",
        ),
    }

def mask_sensitive_text(text: str):
    replacements = {
        "Ahmed Al Rahman": "A***** A* R*****",
        "Amitesh Kumar Singh": "A***** K* S****",
        "1234567890": "********90",
        "John Smith": "J*** S****",
    }
    result = text or ""
    for source, target in replacements.items():
        result = result.replace(source, target)
    return result


def mask_financial_data(text: str, user_role: str):
    if user_role in {"COMPLIANCE_OFFICER", "REFUND_SPECIALIST"}:
        return text
    def replacer(match):
        return "USD ********" if int(match.group(1)) > 1 else match.group(0)
    return re.sub(r"USD\s+(\d+)\s+Million", replacer, text or "", flags=re.IGNORECASE)


def mask_national_id(national_id: str) -> str:
    if not national_id or len(national_id) < 2:
        return "********"
    return "*" * (len(national_id) - 2) + national_id[-2:]


def mask_name(name: str) -> str:
    if not name:
        return ""
    output = []
    for part in name.split():
        output.append(part[0] + "*" if len(part) <= 2 else part[0] + "*" * (len(part) - 2) + part[-1])
    return " ".join(output)


def evaluate_document_access(doc_metadata: dict, user_context: dict) -> bool:
    result = _call_opa_decision(
        "document_access",
        {
            "industry": user_context.get("industry", "banking"),
            "user": {
                "id": user_context.get("userId"),
                "role": user_context.get("userRole"),
                "department": user_context.get("department"),
                "clearance": user_context.get("clearance"),
                "caseAssignment": user_context.get("caseAssignment"),
            },
            "agent": {"id": user_context.get("agentId")},
            "document": doc_metadata or {},
            "action": "READ_DOCUMENT",
            "purpose": user_context.get("purposeOfUse"),
        },
        user_context,
    )
    return _normalize_decision(result.get("decision", "DENY")) == "PERMIT"
