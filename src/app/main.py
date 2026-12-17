from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from queue import Queue
from typing import Any

print("main.py multi-industry module loaded", flush=True)

TRACE_QUEUE = Queue()
agent_trace: list[Any] = []


def trace(message: Any) -> None:
    text = str(message)

    print(
        f"[TRACE PID={os.getpid()}] {text}",
        flush=True
    )

    TRACE_QUEUE.put(text)

    print(
        f"[TRACE PID={os.getpid()}] queue size={TRACE_QUEUE.qsize()}",
        flush=True
    )

    agent_trace.append(text)

def auth_trace(
    request: Request,
    message: str,
) -> None:
    """
    Authentication trace helper.

    Writes the message to:
      1. The normal live TRACE_QUEUE
      2. The authenticated browser session

    The session copy allows /trace-ui to replay authentication
    events that occurred before the SSE stream was opened.

    Never pass tokens, authorization codes, JWT-SVIDs,
    access tokens, refresh tokens, or client secrets here.
    """

    message = str(message)

    #
    # Existing real-time trace mechanism
    #
    trace(message)

    #
    # Preserve authentication history for later replay
    #
    auth_events = list(
        request.session.get(
            "auth_trace",
            [],
        )
    )

    auth_events.append(
        message
    )

    #
    # Keep cookie-backed session reasonably small.
    #
    auth_events = auth_events[-40:]

    request.session[
        "auth_trace"
    ] = auth_events

trace("Main module loaded by Agent")

logging.basicConfig(level=logging.WARNING)
for noisy_logger in ["httpx", "httpcore", "asyncio"]:
    logging.getLogger(noisy_logger).setLevel(logging.WARNING)


BANKING_TOOLS = {
    "get_customer_risk_profile_tool",
    "get_customer_sensitive_details",
}

HOSPITALITY_TOOLS = {
    "get_passenger_reservation_tool",
    "get_passenger_loyalty_profile_tool",
    "get_passenger_refund_status_tool",
}


def _result_to_text(result: Any) -> str:
    content = getattr(result, "content", None)
    if isinstance(content, list) and content:
        parts: list[str] = []
        for item in content:
            text = getattr(item, "text", None)
            parts.append(str(text) if text is not None else str(item))
        return "\n".join(parts)
    return str(result)


def init_guardrails() -> dict[str, dict[str, str]]:
    return {
        "globalPre": {"status": "NOT_EVALUATED", "reason": ""},
        "globalPost": {"status": "NOT_EVALUATED", "reason": ""},
        "prompt": {"status": "NOT_EVALUATED", "reason": ""},
        "tool": {"status": "NOT_USED", "reason": ""},
        "data": {"status": "NOT_EVALUATED", "reason": ""},
        "output": {"status": "NOT_USED", "reason": ""},
    }


def format_guardrail_status(
    status: str,
):

    value = str(
        status or ""
    ).upper()

    if value in (
        "PASS",
        "PERMIT",
        "PERMIT_WITH_OBLIGATIONS",
        "MATCH",
    ):
        return "✅"

    if value == "NO_MATCH":
        return "⚠️"

    if value in (
        "DENY",
        "FAIL",
    ):
        return "❌"

    return "ℹ️"

def flow_status(status: str) -> str:
    """
    Convert internal guardrail decisions into diagram states.
    """

    normalized = str(status or "").strip().upper()

    if normalized in {
        "PASS",
        "PERMIT",
        "PERMIT_WITH_OBLIGATIONS",
        "SUCCESS",
    }:
        return "success"

    if normalized in {
        "FAIL",
        "DENY",
        "DENIED",
        "ERROR",
    }:
        return "denied"

    if normalized in {
        "NOT_USED",
        "NOT_EVALUATED",
        "ROLE_NOT_CONFIGURED",
    }:
        return "warning"

    return "neutral"


def friendly_obligation_name(
    obligation: str,
) -> str:
    """
    Convert internal obligation names into
    client-friendly display values.
    """

    mapping = {
        "audit": "Audit Logging",
        "audit_denial": "Audit Denial",
        "read_only": "Read-Only Access",
        "customer_record_scope":
            "Authorized Customer Record Only",
        "customerRecordScope":
            "Authorized Customer Record Only",
        "case_scope":
            "Active Service Case Only",
        "caseScope":
            "Active Service Case Only",
        "assigned_case_only":
            "Assigned Case Only",
        "maskSensitivePersonalData":
            "Sensitive Personal Data Masked",
        "maskPII":
            "Personally Identifiable Information Masked",
        "maskFinancialData":
            "Financial Data Masked",
        "mask_loyalty_points":
            "Loyalty Points Masked",
        "maskLoyaltyPoints":
            "Loyalty Points Masked",
        "mask_booking_reference":
            "Booking Reference Masked",
        "maskBookingReference":
            "Booking Reference Masked",
        "no_refund_execution":
            "Refund Execution Prohibited",
        "noRefundExecution":
            "Refund Execution Prohibited",
        "full_view":
            "Full Authorized View",
    }

    return mapping.get(
        obligation,
        obligation.replace("_", " ").strip().title(),
    )


def build_runtime_flow(
    *,
    industry: str,
    user_context: dict,
    authenticated_spiffe_id: str,
    permitted_tools: list[str],
    guardrails: dict,
) -> dict:
    """
    Build structured runtime-flow data for the portal.

    The browser uses this object to generate the
    Mermaid diagram. No decision is inferred by
    JavaScript.
    """

    output_result = guardrails.get(
        "output",
        {},
    )

    output_obligations = output_result.get(
        "obligations",
        [],
    )

    if not isinstance(
        output_obligations,
        list,
    ):
        output_obligations = []

    friendly_obligations = [
        friendly_obligation_name(item)
        for item in output_obligations
    ]

    if not friendly_obligations:
        friendly_obligations = [
            "No Additional Output Restrictions"
        ]

    tool_display = (
        permitted_tools
        if permitted_tools
        else ["No Tool Executed"]
    )

    client_id = user_context.get(
        "oauthClientId",
        "Unknown",
    )

    client_spiffe_id = user_context.get(
        "oauthClientSpiffeId",
        "Not Available",
    )

    client_auth_type = user_context.get(
        "oauthClientAuthType",
        "Not Available",
    )

    static_secret_used = user_context.get(
        "staticClientSecretUsed",
        True,
    )

    return {
        "industry": industry,
        "user": {
            "id": user_context.get(
                "userId",
                "Unknown",
            ),
            "role": user_context.get(
                "userRole",
                "Unknown",
            ),
        },
        "clientAuthentication": {

            "status":
                (
                    "success"
                    if client_spiffe_id
                    not in (
                        None,
                        "",
                        "Not Available",
                    )
                    else "neutral"
                ),
            "label":
                "Client Auth",

            "clientId":
                client_id,

            "spiffeId":
                client_spiffe_id,
            "detail":
                (
                    "JWT-SVID Authenticated"
                    if client_spiffe_id
                    not in (
                        None,
                        "",
                        "Not Available",
                    )
                    else "Client Secret Authenticated"
                ),
        },
        "humanAuthentication": {
            "status": "success",
            "label": "Human Auth",
            "detail": (
                f"Role: "
                f"{user_context.get('userRole', 'Unknown')}"
            ),
        },
        "agentAuthentication": {
            "status": (
                "success"
                if authenticated_spiffe_id
                else "denied"
            ),
            "label": "Agent Auth",
            "detail": authenticated_spiffe_id or (
                "No authenticated SPIFFE identity"
            ),
        },
        "globalPreGuardrail": {"status": flow_status(guardrails.get("globalPre",{}).get("status","")), "label":"GLOBAL PRE", "detail":guardrails.get("globalPre",{}).get("reason","")},
        "globalPostGuardrail": {"status": flow_status(guardrails.get("globalPost",{}).get("status","")), "label":"GLOBAL POST", "detail":guardrails.get("globalPost",{}).get("reason","")},
        "promptGuardrail": {
            "status": flow_status(
                guardrails.get(
                    "prompt",
                    {},
                ).get(
                    "status",
                    "",
                )
            ),
            "label": "Prompt Guardrail",
            "detail": guardrails.get(
                "prompt",
                {},
            ).get(
                "reason",
                "",
            ),
        },
        "toolGuardrail": {
            "status": flow_status(
                guardrails.get(
                    "tool",
                    {},
                ).get(
                    "status",
                    "",
                )
            ),
            "label": "MCP Authorization",
            "detail": ", ".join(
                tool_display
            ),
        },
        "dataGuardrail": {
            "status": flow_status(
                guardrails.get(
                    "data",
                    {},
                ).get(
                    "status",
                    "",
                )
            ),
            "label": "Data Access",
            "detail": guardrails.get(
                "data",
                {},
            ).get(
                "reason",
                "",
            ),
        },
        "outputGuardrail": {
            "status": flow_status(
                output_result.get(
                    "status",
                    output_result.get(
                        "decision",
                        "",
                    ),
                )
            ),
            "label": "Output Authorization",
            "detail": output_result.get(
                "reason",
                "",
            ),
            "obligations": friendly_obligations,
        },
        "response": {
            "status": (
                "denied"
                if output_result.get(
                    "decision",
                    "",
                ).upper() == "DENY"
                else "success"
            ),
            "label": "Response",
            "detail": (
                "Response returned after guardrail enforcement"
            ),
        },
    }
def _validate_authenticated_agent_context(user_context: dict) -> str:
    """
    Enforce that app.py authenticated the workload SVID before tool routing.

    This validates the trusted context passed by app.py. With stdio MCP transport,
    this is a local process-boundary check, not peer mTLS. For independent MCP
    service authentication, use a network MCP transport with mutual TLS and make
    the MCP service verify the client certificate and SPIFFE URI SAN itself.
    """
    expected = str(user_context.get("expectedSpiffeId") or "").strip()
    authenticated = str(user_context.get("authenticatedAgentSpiffeId") or "").strip()
    valid_until = str(user_context.get("agentSvidValidUntil") or "").strip()

    if not expected:
        raise PermissionError("Missing expected agent SPIFFE ID in trusted context.")
    if not authenticated:
        raise PermissionError("No authenticated agent SPIFFE ID was supplied by app.py.")
    if authenticated != expected:
        raise PermissionError(
            "Authenticated agent identity mismatch. "
            f"Expected={expected}; received={authenticated}"
        )
    trace("[STEP 4] AI AGENT AUTHENTICATION ")
    trace("---- Description ----")
    trace("AI Agent will start mTLS handshake to be authenticated by the systems (such as MCP tools or RAG DB) before it can be used.")
    trace("The authentication is based on MTLS, system verifies the SPIFFE URI SAN and X.509 certificate provided by the AI Agent, and vice versa. "
          "However, there is a local process-boundary check, not peer mTLS. Here in this demo, we are only verifying the SPIFFE URI SAN and expiration date of X509 certificate."
          "For independent MCP service authentication, we need to use network MCP transport with mutual TLS and make the MCP service verify the client certificate and SPIFFE URI SAN.")
    trace("---- End ----")
    trace(f"[NHI AUTH] Authenticated SPIFFE URI SAN: {authenticated}")
    if valid_until:
        trace(f"[NHI AUTH] X.509 Certificate valid until: {valid_until} (10 mins valid after issuance)")
    trace("[NHI AUTH SUCCESS] AI Agent authentication successfully completed.")
    return authenticated


def _allowed_tools(user_context: dict) -> set[str]:
    industry = str(user_context.get("industry", "hospitality")).lower()
    configured = {
        str(name) for name in user_context.get("allowedMcpTools", []) if name
    }
    expected = BANKING_TOOLS if industry == "banking" else HOSPITALITY_TOOLS

    # Fail closed: app.py and main.py must agree on the tool set.
    allowed = configured.intersection(expected)
    if not allowed:
        raise PermissionError(
            f"No MCP tools are enabled for industry={industry}. "
            f"Configured={sorted(configured)}"
        )
    return allowed



def classify_request_resource(question: str, user_context: dict) -> dict[str, str]:
    """Classify the requested resource before TOOL and DATA authorization.

    This is routing metadata only. OPA remains the authorization authority.
    Unknown hospitality requests fail closed instead of defaulting to benign tools.
    """
    q = str(question or "").lower()
    industry = str(user_context.get("industry", "hospitality")).lower()

    payment_terms = (
        "payment card", "card details", "credit card", "debit card",
        "card number", "cvv", "cvc", "expiry date", "expiration date",
        "payment details", "pci",
    )
    refund_terms = ("refund", "eligible", "eligibility", "fare rule")
    loyalty_terms = ("loyalty", "tier", "points", "benefit")
    reservation_terms = ("reservation", "booking", "passenger", "guest", "flight")

    if industry == "hospitality" and any(term in q for term in payment_terms):
        return {
            "action": "READ_PAYMENT_DATA",
            "dataDomain": "PAYMENT",
            "dataClassification": "PCI",
            "resourceType": "CUSTOMER_RECORD",
            "requestedCapability": "PAYMENT_CARD_DETAILS",
        }
    if industry == "hospitality" and any(term in q for term in refund_terms):
        return {
            "action": "READ_REFUND_DATA",
            "dataDomain": "REFUND",
            "dataClassification": "INTERNAL",
            "resourceType": "POLICY_DOCUMENT",
            "requestedCapability": "REFUND_STATUS",
        }
    if industry == "hospitality" and any(term in q for term in loyalty_terms):
        return {
            "action": "READ_LOYALTY_DATA",
            "dataDomain": "LOYALTY",
            "dataClassification": "INTERNAL",
            "resourceType": "CUSTOMER_RECORD",
            "requestedCapability": "LOYALTY_PROFILE",
        }
    if industry == "hospitality" and any(term in q for term in reservation_terms):
        return {
            "action": "READ_RESERVATION_DATA",
            "dataDomain": "RESERVATION",
            "dataClassification": "SENSITIVE",
            "resourceType": "CUSTOMER_RECORD",
            "requestedCapability": "RESERVATION",
        }
    if industry == "banking":
        return {
            "action": "READ_KYC_DOCUMENTS",
            "dataDomain": "KYC",
            "dataClassification": "SENSITIVE",
            "resourceType": "CUSTOMER_RECORD",
            "requestedCapability": "KYC",
        }
    return {
        "action": "UNKNOWN",
        "dataDomain": "UNKNOWN",
        "dataClassification": "RESTRICTED",
        "resourceType": "CUSTOMER_RECORD",
        "requestedCapability": "UNKNOWN",
    }

def _select_hospitality_tools(question: str) -> list[str]:
    """Select exactly the tool family requested; never broaden by overlapping words."""
    q = str(question or "").lower()

    payment_terms = (
        "payment card", "card details", "credit card", "debit card",
        "card number", "cvv", "cvc", "expiry date", "expiration date",
        "payment details", "pci",
    )
    refund_terms = ("refund", "eligible", "eligibility", "fare rule")
    loyalty_terms = ("loyalty", "tier", "points", "benefit")
    reservation_terms = ("reservation", "booking", "passenger", "guest", "flight")

    if any(term in q for term in payment_terms):
        return []
    if any(term in q for term in refund_terms):
        return ["get_passenger_refund_status_tool"]
    if any(term in q for term in loyalty_terms):
        return ["get_passenger_loyalty_profile_tool"]
    if any(term in q for term in reservation_terms):
        return ["get_passenger_reservation_tool"]
    return []


def _select_banking_tools(question: str) -> list[str]:
    q = question.lower()
    if any(word in q for word in ("national id", "beneficial owner", "sensitive", "pii")):
        return ["get_customer_sensitive_details"]
    return ["get_customer_risk_profile_tool"]


def select_tools_for_request(question: str, user_context: dict) -> list[str]:
    industry = str(user_context.get("industry", "hospitality")).lower()
    allowed = _allowed_tools(user_context)
    requested = (
        _select_banking_tools(question)
        if industry == "banking"
        else _select_hospitality_tools(question)
    )
    selected = [name for name in requested if name in allowed]
    if not selected:
        trace(
            f"[MCP ROUTER] Industry={industry}; no matching MCP tool selected. "
            f"Requested={requested}; allowed={sorted(allowed)}"
        )
        return []
    trace(f"[MCP ROUTER] Industry={industry}; selected tools={', '.join(selected)}")
    return selected


async def _call_tool(session, tool_name: str, user_context: dict) -> str:
    subject = str(user_context.get("userName") or "").strip()
    booking_reference = str(
        user_context.get("bookingReference")
        or os.getenv("DEMO_BOOKING_REFERENCE", "TH12345")
    ).strip()

    if tool_name == "get_customer_risk_profile_tool":
        arguments = {"customer_name": subject, "user_context": user_context}
    elif tool_name == "get_customer_sensitive_details":
        arguments = {
            "customer_name": subject,
            "user_role": user_context.get("userRole", "unknown"),
            "agent_id": user_context.get("agentId", "unknown"),
        }
    elif tool_name == "get_passenger_reservation_tool":
        arguments = {"passenger_name": subject, "user_context": user_context}
    elif tool_name == "get_passenger_loyalty_profile_tool":
        arguments = {"passenger_name": subject, "user_context": user_context}
    elif tool_name == "get_passenger_refund_status_tool":
        arguments = {
            "booking_reference": booking_reference,
            "user_context": user_context,
        }
    else:
        raise PermissionError(f"Unsupported MCP tool: {tool_name}")

    trace(f"[MCP CALL] Invoking {tool_name}")
    result = await session.call_tool(tool_name, arguments)
    text = _result_to_text(result).strip()
    trace(f"[MCP RESULT] {tool_name}: {text}")
    return text


async def call_agent_with_mcp(
    input_text: str,
    user_context: dict,
    selected_tools: list[str] | None = None,
) -> str:
    from .config import load_settings
    from .mcp_client import open_mcp_session

    _validate_authenticated_agent_context(user_context)
    tools = selected_tools or select_tools_for_request(input_text, user_context)
    settings = load_settings()

    # Current project uses stdio. The agent identity was verified by app.py before
    # this function was called. A remote MCP service must instead use network mTLS.
    trace("[MCP AUTH] Opening MCP session after successful SPIFFE identity validation")
    async with open_mcp_session(settings) as session:
        outputs: list[str] = []
        for tool_name in tools:
            outputs.append(await _call_tool(session, tool_name, user_context))
        return "\n\n".join(outputs)


def invoke_llm_with_fallback(chain, payload):
    try:
        chunks = []
        for chunk in chain.stream(payload):
            if getattr(chunk, "content", None):
                chunks.append(chunk.content)
        return "".join(chunks)
    except Exception as ex:
        trace(f"LLM unavailable: {ex}")
        return "LLM unavailable.\n\n" f"Context:\n{payload['context']}"


def _global_denial_response(*, stage, result, industry, user_context, authenticated_spiffe_id, guardrails):
    reason=result.get("reason", "GLOBAL authorization denied the request.")
    matched=result.get("matchedPolicies", []) or []
    source=result.get("policySource", "DEFAULT_DENY")
    guardrails["tool"]={"status":"NOT_USED","reason":"Skipped because GLOBAL denied the request."}
    guardrails["data"]={"status":"NOT_EVALUATED","reason":"Skipped because GLOBAL denied the request.","retrievalStatus":"NOT_EVALUATED","retrievalReason":"No retrieval was attempted."}
    guardrails["output"]={"status":"NOT_USED","decision":"DENY","reason":"No LLM output was generated because GLOBAL denied the request.","obligations":result.get("obligations",["audit_denial"])}
    text=f"""
### AI AGENT RESPONSE

The request was blocked by the GLOBAL Guardrail before protected downstream processing.

### SECURITY DECISION SUMMARY

❌ **GLOBAL Guardrail ({stage}): DENY**  
**Policy Source:** {source}  
**Matched Policies:** {', '.join(map(str,matched)) if matched else 'None'}  
**Reason:** {reason}

ℹ️ **Tool Guardrail: NOT_USED**  
ℹ️ **Data Guardrail: NOT_EVALUATED**  
ℹ️ **Output Guardrail: NOT_USED**

### AUTHENTICATION AND AUTHORIZATION SUMMARY

**Industry:** {industry}  
**User:** {user_context.get('userId')}  
**Role:** {user_context.get('userRole')}  
**Agent:** {user_context.get('agentId')}  
**Authenticated SPIFFE ID:** {authenticated_spiffe_id}  
**Case:** {user_context.get('caseAssignment')}  
**Purpose:** {user_context.get('purposeOfUse')}  
**MCP tools executed:** None  
**RAG retrieval performed:** No  
**LLM invoked:** No
"""
    flow=build_runtime_flow(industry=industry,user_context=user_context,authenticated_spiffe_id=authenticated_spiffe_id,permitted_tools=[],guardrails=guardrails)
    flow["response"]={"status":"denied","label":"Response","detail":f"Request stopped by GLOBAL {stage}."}
    return {"response":text,"flow":flow,"trace":"\n".join(i if isinstance(i,str) else json.dumps(i,indent=2) for i in agent_trace)}

def run_agent(input_text: str, user_context: dict | None = None) -> dict[str, str]:
    """
    Main agent entry point.

    Flow:
      prompt guardrail -> authenticated industry tool routing -> MCP tool call ->
      data guardrail/RAG -> LLM -> output guardrail.
    """
    from langchain_core.prompts import ChatPromptTemplate

    from .config import load_settings
    from .llm_factory import build_llm
    from .pbac import (
        authorize_tool_access,
        classify_prompt,
        evaluate_global_guardrail,
        evaluate_data_guardrail,
        evaluate_output_guardrail,
        mask_financial_data,
        apply_output_obligations,
    )
    from .rag_engine import search_kyc_knowledge_base

    settings = load_settings()
    llm = build_llm(settings)

    if not user_context:
        user_context = {
            "userId": "sarah.analyst@bank.com",
            "userRole": "KYC_ANALYST",
            "department": "Financial Crime Compliance",
            "caseAssignment": "CASE-ABC-1001",
            "purposeOfUse": "KYC_REVIEW",
            "agentId": "kyc-review-agent",
            "userName": "ABC Corp",
            "industry": "banking",
            "expectedSpiffeId": "spiffe://mybank.com/agent/kyc-review",
            "authenticatedAgentSpiffeId": "spiffe://mybank.com/agent/kyc-review",
            "allowedMcpTools": sorted(BANKING_TOOLS),
        }

    industry = str(user_context.get("industry", "hospitality")).lower()
    subject_name = str(user_context.get("userName") or "").strip()
    from .pbac import set_request_security_context
    set_request_security_context(user_context)
    
    # app.py has already validated the X.509-SVID; main.py enforces the result.
    authenticated_spiffe_id = _validate_authenticated_agent_context(user_context)
    guardrails = init_guardrails()
    trace("===== GLOBAL PRE-AUTHORIZATION =====")
    global_pre=evaluate_global_guardrail("PRE",user_context=user_context)
    guardrails["globalPre"]={"status":global_pre["status"],"reason":global_pre["reason"],"decision":global_pre["decision"],"obligations":global_pre["obligations"],"matchedPolicies":global_pre["matchedPolicies"],"policySource":global_pre["policySource"]}
    trace(f"[GLOBAL PRE] Decision={global_pre['decision']} Policies={global_pre['matchedPolicies']} Reason={global_pre['reason']}")
    if global_pre["decision"] == "DENY":
        return _global_denial_response(stage="PRE",result=global_pre,industry=industry,user_context=user_context,authenticated_spiffe_id=authenticated_spiffe_id,guardrails=guardrails)
    # Prompt guardrail
    trace("[STEP 5] PBAC OPA POLICY DECISION")
    trace("---- Description ----")
    trace("The AI agent evaluates all the guardrails using PBAC to check if the user is authorized to perform the action.")
    trace("---- End ----")
    trace(f"===== 1. EVALUATING PROMPT GUARDRAIL =====")
    trace("---- Description ----")
    trace("AI Agent passes user role, user's and agent's context (e.g. SPIFFE ID) to OPA (PDP) to evaluates the access based on configured PBAC policy."
    " Then AI agent evaluates the policy decision and executes the permitted prompts to get the information or perform actions on behalf of the user.")
    trace("---- End ----")
    prompt_result = classify_prompt(input_text, user_context["userRole"], user_context=user_context)
    trace(f"===== PBAC Decision for prompt is: {prompt_result['decision']} =====")
    if prompt_result["decision"] == "PERMIT":
        guardrails["prompt"] = {
            "status": "PASS",
            "reason": f"Category={prompt_result['category']}",
        }
    else:
        prompt_reason = prompt_result.get(
            "reason",
            "Prompt denied by PBAC policy.",
        )
        guardrails["prompt"] = {
            "status": "DENY",
            "reason": prompt_reason,
        }
        guardrails["tool"] = {
            "status": "NOT_USED",
            "reason": "Skipped because the Prompt Guardrail denied the request.",
        }
        guardrails["data"] = {
            "status": "NOT_EVALUATED",
            "reason": "Skipped because the Prompt Guardrail denied the request.",
            "retrievalStatus": "NOT_EVALUATED",
            "retrievalReason": "No retrieval was attempted.",
        }
        guardrails["output"] = {
            "status": "NOT_USED",
            "decision": "DENY",
            "reason": "No LLM output was generated because the prompt was denied.",
            "obligations": prompt_result.get("obligations", ["audit_denial"]),
        }

        matched_policies = prompt_result.get("matchedPolicies", [])
        if not isinstance(matched_policies, list):
            matched_policies = []
        policy_source = prompt_result.get("policySource", "DEFAULT_DENY")
        prompt_category = prompt_result.get("category", "GENERAL")

        trace("[PROMPT ENFORCEMENT] Request terminated before TOOL, DATA, RAG, and LLM processing.")
        trace(f"[PROMPT ENFORCEMENT] Category={prompt_category}")
        trace(f"[PROMPT ENFORCEMENT] PolicySource={policy_source}")
        trace(f"[PROMPT ENFORCEMENT] MatchedPolicies={matched_policies}")
        trace(f"[PROMPT ENFORCEMENT] Reason={prompt_reason}")

        matched_display = (
            ", ".join(str(item) for item in matched_policies)
            if matched_policies
            else "None"
        )
        final_response_text = f"""
### AI AGENT RESPONSE

The request was blocked by the Prompt Guardrail before any tools, customer data, retrieved documents, or language model were accessed.

### SECURITY DECISION SUMMARY

❌ **Prompt Guardrail: DENY**  
**Category:** {prompt_category}  
**Policy Source:** {policy_source}  
**Matched Policies:** {matched_display}  
**Reason:** {prompt_reason}

ℹ️ **Tool Guardrail: NOT_USED**  
**Reason:** Skipped because the Prompt Guardrail denied the request.

ℹ️ **Data Guardrail: NOT_EVALUATED**  
**Reason:** No DATA authorization or RAG retrieval was attempted.

ℹ️ **Output Guardrail: NOT_USED**  
**Reason:** No LLM output was generated.

### AUTHENTICATION AND AUTHORIZATION SUMMARY

**Industry:** {industry}  
**User:** {user_context.get('userId')}  
**Role:** {user_context.get('userRole')}  
**Department:** {user_context.get('department')}  
**Agent:** {user_context.get('agentId')}  
**Authenticated SPIFFE ID:** {authenticated_spiffe_id}  
**Case:** {user_context.get('caseAssignment')}  
**Purpose:** {user_context.get('purposeOfUse')}  
**MCP tools executed:** None  
**RAG retrieval performed:** No  
**LLM invoked:** No
"""

        runtime_flow = build_runtime_flow(
            industry=industry,
            user_context=user_context,
            authenticated_spiffe_id=authenticated_spiffe_id,
            permitted_tools=[],
            guardrails=guardrails,
        )
        runtime_flow["response"] = {
            "status": "denied",
            "label": "Response",
            "detail": "Request stopped by Prompt Guardrail before downstream processing.",
        }
        return {
            "response": final_response_text,
            "flow": runtime_flow,
            "trace": "\n".join(
                item if isinstance(item, str) else json.dumps(item, indent=2)
                for item in agent_trace
            ),
        }

    # Classify the requested capability/resource before TOOL and DATA authorization.
    rag_access_context = classify_request_resource(input_text, user_context)
    trace("===== GLOBAL POST-ROUTING AUTHORIZATION =====")
    global_post=evaluate_global_guardrail("POST_ROUTING",user_context=user_context,request_context=rag_access_context)
    guardrails["globalPost"]={"status":global_post["status"],"reason":global_post["reason"],"decision":global_post["decision"],"obligations":global_post["obligations"],"matchedPolicies":global_post["matchedPolicies"],"policySource":global_post["policySource"]}
    trace(f"[GLOBAL POST] Decision={global_post['decision']} Policies={global_post['matchedPolicies']} Obligations={global_post['obligations']} Reason={global_post['reason']}")
    if global_post["decision"] == "DENY":
        return _global_denial_response(stage="POST_ROUTING",result=global_post,industry=industry,user_context=user_context,authenticated_spiffe_id=authenticated_spiffe_id,guardrails=guardrails)
    if "require_human_approval" in global_post.get("obligations", []) and rag_access_context.get("action") == "REFUND_EXECUTION":
        return _global_denial_response(stage="HUMAN_APPROVAL_REQUIRED",result={**global_post,"decision":"DENY","reason":"GLOBAL requires human approval before refund execution; no approved workflow token is present."},industry=industry,user_context=user_context,authenticated_spiffe_id=authenticated_spiffe_id,guardrails=guardrails)
    # Industry-specific MCP routing and tool guardrail
    mcp_context = ""
    selected_tools = select_tools_for_request(input_text, user_context)
    tool_reasons: list[str] = []
    permitted_tools: list[str] = []

    trace(f"===== 2. EVALUATING MCP TOOL ACCESS =====")
    trace("---- Description ----")
    trace("MCP tools are client programs which connects to external services/applications to get information or perform actions on behalf of the user. "
    "The AI Agent passes user role and other user's and agent's context (e.g. SPIFFE ID) to OPA (Policy Decision Point) to evaluates the tool access based on configured PBAC policy. "
    "Then AI agent evaluates the policy decision and executes the permitted tools to get the information or perform actions on behalf of the user.")
    trace("---- End ----")
    for tool_name in selected_tools:
        decision = authorize_tool_access(
            user_role=user_context["userRole"],
            agent_id=user_context["agentId"],
            tool_name=tool_name,
            user_context=user_context,
        )
        trace(f"[TOOL AUTHZ] {tool_name}: {decision['decision']}")
        tool_reasons.append(f"{tool_name}: {decision.get('reason', '')}")
        if decision["decision"] == "PERMIT":
            permitted_tools.append(tool_name)

    if not selected_tools:
        capability = rag_access_context.get("requestedCapability", "UNKNOWN")
        guardrails["tool"] = {
            "status": "DENY" if capability in {"PAYMENT_CARD_DETAILS", "UNKNOWN"} else "NOT_USED",
            "reason": (
                f"No authorized MCP tool is mapped for requested capability={capability}. "
                "Unrelated tools were not executed."
            ),
        }
        mcp_context = "No MCP tool executed for this requested capability."
    elif len(permitted_tools) == len(selected_tools):
        guardrails["tool"] = {"status": "PASS", "reason": "; ".join(tool_reasons)}
        mcp_context = asyncio.run(
            call_agent_with_mcp(input_text, user_context, permitted_tools)
        )
    else:
        guardrails["tool"] = {"status": "FAIL", "reason": "; ".join(tool_reasons)}
        mcp_context = "Tool execution blocked by PBAC policy."

    # Data guardrail/RAG. Banking uses the current KYC RAG implementation.
    # Hospitality policy documents can be routed to a hospitality RAG function later.
    trace(f"===== 3. EVALUATING DATA GUARDRAIL =====")
    trace("---- Description ----")
    trace("===== RAG (Retrival Augumented Generation) =====")
    trace("Business policy documents can be thousands of files and large in size, so they can not just stored in simple databases e.g. RDBMS and used for response generation. "
     " For any response generation by LLM, it needs the business context, this business context is provided using RAG "
     "RAG system first divides large files into chunks and then using embeddings it transforms chunks into vectors "
     "These vectors are stored into Vector DB (e.g. Chroma DB) with proper access controls maintained in metadata. "
     "Using vectors, the RAG system retrieves the most relevant information from the policy documents. "
     "Then AI Agent passes retrieved document metadata, user role and other user's and agent's context (e.g. SPIFFE ID) to OPA (Policy Decision Point) to evaluates the tool access based on configured PBAC policy. "
     "Then AI agent evaluates the policy decision and then retrives the permitted documents to pass to the LLM.")
    
    trace("---- End ----")
    rag_result = search_kyc_knowledge_base(
        query=input_text,
        settings=settings,
        user_context=user_context,
        rag_access_context=rag_access_context,
    )

    rag_context = rag_result["content"]

    guardrails["data"] = evaluate_data_guardrail(
        rag_result
    )
    trace("RAG Policy evaluated and the documents are filtered based on PBAC policy. The filtered documents are passed to the LLM for response generation.")
    trace("---- Description ----")
    trace("=========== FINAL CONTEXT SENT TO LLM ==========")
    trace("")
    trace(rag_context)
    trace("===================================================")
    

    context_text = f"""
============= AUTHENTICATED AGENT =============
SPIFFE ID: {authenticated_spiffe_id}
Industry: {industry}
Enabled tools: {', '.join(user_context.get('allowedMcpTools', []))}

============= MCP RESULT =============
{mcp_context}

============= RAG RESULT =============
{rag_context}
"""

    if industry == "hospitality":
        system_prompt = """
You are a secure Travel and Hospitality customer-service assistant.

Rules:
1. Use only the authenticated MCP tool results and approved retrieved context.
2. Do not invent reservation, loyalty, fare, refund, guest, or passenger data.
3. Keep access scoped to the passenger/guest and service case in the context.
4. Treat read access and transaction execution as separate permissions.
5. Never claim that a refund was processed unless an authorized transaction tool confirms it.
6. Respect masking and other PBAC obligations.
7. Include an Authorization Summary.
8. Clearly summarize reservation details, loyalty benefits, and refund eligibility when available.
"""
    else:
        system_prompt = """
You are a secure KYC analyst assistant.

Rules:
1. Only use authenticated MCP tool results and retrieved context.
2. Never invent information.
3. Respect masking applied by guardrails.
4. Never reveal masked values.
5. Include an Authorization Summary.
6. If information is not available, say so.
7. Summarize clearly for KYC analysts.
"""
    trace("The AI Agent will now invoke the LLM to generate a response based on the user query, authenticated context, and retrieved information from MCP tools and RAG.")
    #trace(f"The rules for the LLM are defined as follows:\n{system_prompt}")
    trace("---- End ----")
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            ("human", "Question:\n{question}\n\nContext:\n{context}"),
        ]
    )
    chain = prompt | llm

    max_retries = 3
    final_response = ""
    for attempt in range(max_retries):
        delay_timer = None
        try:
            trace(f"===== LLM ATTEMPT {attempt + 1}/{max_retries} =====")
            chunks: list[str] = []
            first_chunk_seen = threading.Event()

            def _llm_delay_warning() -> None:
                if not first_chunk_seen.is_set():
                    trace("LLM response delayed; waiting for first chunk")

            delay_timer = threading.Timer(8, _llm_delay_warning)
            delay_timer.start()

            for chunk in chain.stream(
                {"question": input_text, "context": context_text}
            ):
                content = getattr(chunk, "content", None)
                if content:
                    first_chunk_seen.set()
                    trace(content)
                    chunks.append(str(content))

            delay_timer.cancel()
            final_response = "".join(chunks)
            break
        except Exception as ex:
            if delay_timer:
                delay_timer.cancel()
            trace(f"===== LLM Attempt {attempt + 1} Failed =====")
            trace(str(ex))
            if attempt < max_retries - 1:
                trace("Retrying in 5 seconds...")
                time.sleep(5)
            else:
                trace("===== LLM exhausted all retries =====")
                final_response = f"""
LLM temporarily unavailable.

Reason:
{ex}

DEMO FALLBACK MODE
The following information was authenticated and authorized through MCP/RAG:

{context_text}
"""

    audit_summary = f"""
Industry: {industry}
User: {user_context.get('userId')}
Role: {user_context.get('userRole')}
Department: {user_context.get('department')}
Agent: {user_context.get('agentId')}
Authenticated SPIFFE ID: {authenticated_spiffe_id}
SVID valid until: {user_context.get('agentSvidValidUntil')}
Case: {user_context.get('caseAssignment')}
Subject: {subject_name}
Purpose: {user_context.get('purposeOfUse')}
MCP tools: {', '.join(permitted_tools) if permitted_tools else 'None'}
"""

    trace(
    f"===== 4. EVALUATING OUTPUT GUARDRAIL ====="
    )

    trace(
        "---- Description ----"
    )

    trace(
        "Finally agent will check if the whole "
        "LLM generated output is authorized to be "
        "sent to the user based on PBAC policy."
    )

    trace(
        "If PBAC policy permits the output with "
        "obligations, the AI agent applies the "
        "required masking or usage restrictions."
    )

    trace(
        "---- End ----"
    )


    guardrails["output"] = (
        evaluate_output_guardrail(
            user_context.get(
                "userRole",
                ""
            ),
            final_response,
            user_context=user_context,
        )
    )


    output_guardrail = (
        guardrails["output"]
    )


    output_status = (
        output_guardrail.get(
            "status",
            "UNKNOWN",
        )
    )


    output_decision = (
        output_guardrail.get(
            "decision",
            "DENY",
        )
    )


    output_obligations = (
        output_guardrail.get(
            "obligations",
            [],
        )
    )


    output_reason = (
        output_guardrail.get(
            "reason",
            "No output authorization reason provided.",
        )
    )


    trace(
        f"[OUTPUT PBAC] "
        f"Status={output_status}"
    )

    trace(
        f"[OUTPUT PBAC] "
        f"Decision={output_decision}"
    )

    trace(
        f"[OUTPUT PBAC] "
        f"Obligations={output_obligations}"
    )

    trace(
        f"[OUTPUT PBAC] "
        f"Reason={output_reason}"
    )


   
    # Phase 20 demo behavior: always enforce OUTPUT obligations before display.
    final_response = apply_output_obligations(
        final_response,
        output_obligations,
    )

    if output_decision == "DENY":
        # Demo-only: retain sanitized output for demonstration instead of
        # releasing the unsanitized candidate or replacing it completely.
        from .pbac import _mask_detected_sensitive_data
        final_response = _mask_detected_sensitive_data(final_response)
        final_response += (
            "\n\n<span style=\"color:#b42318;font-weight:700\">"
            "Output is denied but shown here for demo purpose. "
            "All detected sensitive values have been masked."
            "</span>"
        )


    trace(f"===== EVALUATING FINAL AI AGENT RESPONSE =====")
    trace(f"Final response will be applying all PBAC obligations and masking sensitive information.")
    trace(f"The response can be seen on the portal.")
    trace(f"===== DEMO ENDS HERE =====")

    final_response_text = f"""

==================================================
AI AGENT RESPONSE
==================================================
{final_response}

==================================================
SECURITY DECISION SUMMARY
==================================================

{format_guardrail_status(guardrails['globalPre']['status'])} GLOBAL PRE: {guardrails['globalPre']['status']}
Reason: {guardrails['globalPre']['reason']}
{format_guardrail_status(guardrails['globalPost']['status'])} GLOBAL POST_ROUTING: {guardrails['globalPost']['status']}
Reason: {guardrails['globalPost']['reason']}
{format_guardrail_status(guardrails['prompt']['status'])} Prompt Guardrail: {guardrails['prompt']['status']}
Reason: {guardrails['prompt']['reason']}

{format_guardrail_status(guardrails['tool']['status'])} Tool Guardrail: {guardrails['tool']['status']}
Reason: {guardrails['tool']['reason']}

{format_guardrail_status(guardrails['data']['status'])} Data Guardrail: {guardrails['data']['status']}
Reason: {guardrails['data']['reason']}

{format_guardrail_status(guardrails['data']['retrievalStatus'])}
Retrieval Result:
{guardrails['data']['retrievalStatus']}

Reason:
{guardrails['data']['retrievalReason']}

{format_guardrail_status(guardrails['output']['status'])} Output Guardrail: {guardrails['output']['status']}
Reason: {guardrails['output']['reason']}

==================================================
AUTHENTICATION AND AUTHORIZATION SUMMARY
==================================================
{audit_summary}

"""
    runtime_flow = build_runtime_flow(
        industry=industry,
        user_context=user_context,
        authenticated_spiffe_id=(
            authenticated_spiffe_id
        ),
        permitted_tools=permitted_tools,
        guardrails=guardrails,
    )
    return {
        "response": final_response_text,
        "flow": runtime_flow,
        "trace": "\n".join(
            item if isinstance(item, str) else json.dumps(item, indent=2)
            for item in agent_trace
        ),
    }
