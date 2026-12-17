"""Enhanced KYC MCP server for the MyBank PBAC demo.

Business capabilities exposed through MCP:
- Existing customer risk profile lookup (preserved)
- KYC case creation
- Sanctions screening
- Customer intelligence retrieval
- Compliance escalation
- EDD approval

Authorization modes:
- external (default): delegates every tool decision to app.pbac.authorize_tool_access
- local: uses a demo role/tool matrix for standalone MCP testing

Run with stdio:
    python kyc_mcp_server.py
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from itertools import count
from typing import Any, Dict, Literal, Optional

from mcp.server.fastmcp import FastMCP

logger = logging.getLogger("kyc-mcp-server")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))

mcp = FastMCP("MyBank KYC Business Capabilities")

EXPECTED_AGENT_ID = os.getenv(
    "EXPECTED_SPIFFE_ID",
    "spiffe://mybank.com/agent/kyc-review",
)
AUTHZ_MODE = os.getenv("MCP_DEMO_AUTHZ_MODE", "external").lower()

CUSTOMERS: Dict[str, Dict[str, Any]] = {
    "ABC Corp": {
        "customerId": "CUST-1001",
        "customerName": "ABC Corp",
        "country": "United Kingdom",
        "caseId": "CASE-ABC-1001",
        "riskRating": "HIGH",
        "riskScore": 88,
        "kycStatus": "ENHANCED_DUE_DILIGENCE_REQUIRED",
        "onboardingStatus": "ON_HOLD",
        "businessType": "International Trading",
        "annualRevenue": 125000000,
        "beneficialOwners": ["A. Example", "B. Example"],
        "highRiskCountries": ["Country-X"],
        "adverseMediaCount": 3,
    },
    "XYZ Retail": {
        "customerId": "CUST-1002",
        "customerName": "XYZ Retail",
        "country": "India",
        "caseId": "CASE-XYZ-2001",
        "riskRating": "LOW",
        "riskScore": 22,
        "kycStatus": "COMPLETE",
        "onboardingStatus": "ACTIVE",
        "businessType": "Retail",
        "annualRevenue": 8500000,
        "beneficialOwners": ["C. Example"],
        "highRiskCountries": [],
        "adverseMediaCount": 0,
    },
}

SANCTIONS_RESULTS: Dict[str, Dict[str, Any]] = {
    "ABC Corp": {
        "screeningStatus": "POTENTIAL_MATCH",
        "hitCount": 2,
        "watchlists": ["Demo Global Sanctions List", "Demo PEP List"],
        "matchConfidence": 87,
        "recommendedAction": "MANUAL_REVIEW",
    },
    "XYZ Retail": {
        "screeningStatus": "CLEAR",
        "hitCount": 0,
        "watchlists": [],
        "matchConfidence": 0,
        "recommendedAction": "NO_ACTION",
    },
}

CASES: Dict[str, Dict[str, Any]] = {}
ESCALATIONS: Dict[str, Dict[str, Any]] = {}
EDD_REVIEWS: Dict[str, Dict[str, Any]] = {}
_case_sequence = count(1001)
_escalation_sequence = count(5001)

LOCAL_POLICY = {
    "BRANCH_USER": {
        "get_customer_risk_profile",
    },
    "KYC_ANALYST": {
        "get_customer_risk_profile",
        "screen_customer_sanctions",
        "get_customer_intelligence",
        "create_kyc_case",
        "submit_compliance_escalation",
    },
    "COMPLIANCE_OFFICER": {
        "get_customer_risk_profile",
        "screen_customer_sanctions",
        "get_customer_intelligence",
        "create_kyc_case",
        "submit_compliance_escalation",
        "approve_edd_review",
    },
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_customer_name(customer_name: str) -> str:
    wanted = customer_name.strip().casefold()
    for registered_name in CUSTOMERS:
        if registered_name.casefold() == wanted:
            return registered_name
    return customer_name.strip()


def audit_context(user_context: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "userId": user_context.get("userId", "unknown"),
        "userRole": user_context.get("userRole", "unknown"),
        "department": user_context.get("department", "unknown"),
        "caseAssignment": user_context.get("caseAssignment", "unknown"),
        "purposeOfUse": user_context.get("purposeOfUse", "unknown"),
        "agentId": user_context.get("agentId", "unknown"),
    }


def decision_envelope(
    *,
    status: str,
    tool_name: str,
    user_context: Dict[str, Any],
    reason: str,
    data: Optional[Dict[str, Any]] = None,
    obligations: Optional[list[str]] = None,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "status": status,
        "toolGuardrail": "PASS" if status not in {"DENIED", "ERROR"} else "FAIL",
        "tool": tool_name,
        "timestamp": utc_now(),
        "reason": reason,
        "obligations": obligations or [],
        "audit": audit_context(user_context),
    }
    if data is not None:
        result["data"] = data
    return result


def local_authorize_tool_access(
    user_role: str,
    agent_id: str,
    tool_name: str,
) -> Dict[str, Any]:
    normalized_role = str(user_role or "").upper()
    if agent_id != EXPECTED_AGENT_ID:
        return {
            "decision": "DENY",
            "reason": f"Untrusted agent identity: {agent_id}",
            "obligations": [],
        }
    if tool_name not in LOCAL_POLICY.get(normalized_role, set()):
        return {
            "decision": "DENY",
            "reason": f"{normalized_role or 'UNKNOWN'} cannot invoke {tool_name}",
            "obligations": [],
        }
    obligations = ["audit_tool_execution"]
    if normalized_role == "KYC_ANALYST" and tool_name == "get_customer_risk_profile":
        obligations.append("mask_sensitive_fields")
    return {
        "decision": "PERMIT",
        "reason": "Demo PBAC policy permitted the MCP capability",
        "obligations": obligations,
    }


def authorize_tool(tool_name: str, user_context: Dict[str, Any]) -> Dict[str, Any]:
    user_role = user_context.get("userRole", "unknown")
    agent_id = user_context.get("agentId", "unknown")

    if AUTHZ_MODE == "local":
        return local_authorize_tool_access(user_role, agent_id, tool_name)

    try:
        try:
            from app.pbac import authorize_tool_access
        except ImportError:
            from src.app.pbac import authorize_tool_access

        decision = authorize_tool_access(
            user_role=user_role,
            agent_id=agent_id,
            tool_name=tool_name,
        )
        if not isinstance(decision, dict):
            raise TypeError("authorize_tool_access must return a dictionary")
        return decision
    except Exception as exc:
        logger.exception("PBAC tool authorization failed")
        return {
            "decision": "DENY",
            "reason": f"Authorization service unavailable: {exc}",
            "obligations": [],
        }


def permit_or_denial(tool_name: str, user_context: Dict[str, Any]) -> tuple[bool, Dict[str, Any]]:
    decision = authorize_tool(tool_name, user_context)
    permitted = str(decision.get("decision", "DENY")).upper() == "PERMIT"
    if permitted:
        return True, decision
    return False, decision_envelope(
        status="DENIED",
        tool_name=tool_name,
        user_context=user_context,
        reason=str(decision.get("reason", "PBAC denied the MCP capability")),
        obligations=list(decision.get("obligations", [])),
    )


@mcp.tool()
def get_customer_risk_profile(
    customer_name: str,
    user_context: Dict[str, Any],
) -> Dict[str, Any]:
    """Return a customer's KYC risk profile after PBAC tool authorization.

    Use for read-only questions about risk rating, KYC status, onboarding status,
    business type, revenue, country, and assigned case.
    """
    tool_name = "get_customer_risk_profile"
    logger.info("MCP tool called: %s", tool_name)
    try:
        permitted, result = permit_or_denial(tool_name, user_context)
        if not permitted:
            return result

        customer = CUSTOMERS.get(normalize_customer_name(customer_name))
        if not customer:
            return decision_envelope(
                status="NOT_FOUND",
                tool_name=tool_name,
                user_context=user_context,
                reason=f"Customer not found: {customer_name}",
            )

        data = {
            "customerId": customer["customerId"],
            "customerName": customer["customerName"],
            "country": customer["country"],
            "caseId": customer["caseId"],
            "riskRating": customer["riskRating"],
            "riskScore": customer["riskScore"],
            "kycStatus": customer["kycStatus"],
            "onboardingStatus": customer["onboardingStatus"],
            "businessType": customer["businessType"],
            "annualRevenue": customer["annualRevenue"],
        }
        return decision_envelope(
            status="SUCCESS",
            tool_name=tool_name,
            user_context=user_context,
            reason="Customer risk profile retrieved",
            data=data,
            obligations=list(result.get("obligations", [])),
        )
    except Exception as exc:
        logger.exception("MCP tool failed: %s", tool_name)
        return decision_envelope(
            status="ERROR",
            tool_name=tool_name,
            user_context=user_context,
            reason=str(exc),
        )


@mcp.tool()
def create_kyc_case(
    customer_name: str,
    investigation_reason: str,
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"],
    user_context: Dict[str, Any],
) -> Dict[str, Any]:
    """Create a governed KYC investigation case for an existing customer.

    Use when the user asks to open, create, or start a KYC investigation.
    """
    tool_name = "create_kyc_case"
    logger.info("MCP tool called: %s", tool_name)
    try:
        permitted, result = permit_or_denial(tool_name, user_context)
        if not permitted:
            return result

        customer_key = normalize_customer_name(customer_name)
        customer = CUSTOMERS.get(customer_key)
        if not customer:
            return decision_envelope(
                status="NOT_FOUND",
                tool_name=tool_name,
                user_context=user_context,
                reason=f"Customer not found: {customer_name}",
            )
        if not investigation_reason.strip():
            return decision_envelope(
                status="INVALID_REQUEST",
                tool_name=tool_name,
                user_context=user_context,
                reason="Investigation reason is required",
            )

        case_id = f"KYC-{next(_case_sequence)}"
        record = {
            "caseId": case_id,
            "customerId": customer["customerId"],
            "customerName": customer["customerName"],
            "priority": priority,
            "status": "OPEN",
            "reason": investigation_reason.strip(),
            "createdBy": user_context.get("userId", "unknown"),
            "createdByAgent": user_context.get("agentId", "unknown"),
            "createdAt": utc_now(),
            "recommendedActions": [
                "Refresh customer due diligence",
                "Run sanctions and PEP screening",
                "Review beneficial ownership evidence",
            ],
        }
        CASES[case_id] = record
        return decision_envelope(
            status="SUCCESS",
            tool_name=tool_name,
            user_context=user_context,
            reason="KYC investigation case created",
            data=record,
            obligations=list(result.get("obligations", [])),
        )
    except Exception as exc:
        logger.exception("MCP tool failed: %s", tool_name)
        return decision_envelope(status="ERROR", tool_name=tool_name, user_context=user_context, reason=str(exc))


@mcp.tool()
def screen_customer_sanctions(
    customer_name: str,
    screening_reason: str,
    user_context: Dict[str, Any],
) -> Dict[str, Any]:
    """Run a sanctions and PEP screening simulation for a customer.

    Use when the user requests sanctions, watchlist, or PEP screening.
    """
    tool_name = "screen_customer_sanctions"
    logger.info("MCP tool called: %s", tool_name)
    try:
        permitted, result = permit_or_denial(tool_name, user_context)
        if not permitted:
            return result

        customer_key = normalize_customer_name(customer_name)
        customer = CUSTOMERS.get(customer_key)
        if not customer:
            return decision_envelope(
                status="NOT_FOUND",
                tool_name=tool_name,
                user_context=user_context,
                reason=f"Customer not found: {customer_name}",
            )

        screening = dict(SANCTIONS_RESULTS.get(customer_key, {}))
        screening.update(
            {
                "customerId": customer["customerId"],
                "customerName": customer["customerName"],
                "screeningReason": screening_reason.strip(),
                "screenedAt": utc_now(),
                "screeningProvider": "MyBank Demo Screening Gateway",
            }
        )
        return decision_envelope(
            status="SUCCESS",
            tool_name=tool_name,
            user_context=user_context,
            reason="Sanctions screening completed",
            data=screening,
            obligations=list(result.get("obligations", [])),
        )
    except Exception as exc:
        logger.exception("MCP tool failed: %s", tool_name)
        return decision_envelope(status="ERROR", tool_name=tool_name, user_context=user_context, reason=str(exc))


@mcp.tool()
def get_customer_intelligence(
    customer_name: str,
    user_context: Dict[str, Any],
) -> Dict[str, Any]:
    """Return consolidated customer intelligence for KYC decision support.

    Use for adverse media, high-risk geography, ownership, and recommended next action.
    """
    tool_name = "get_customer_intelligence"
    logger.info("MCP tool called: %s", tool_name)
    try:
        permitted, result = permit_or_denial(tool_name, user_context)
        if not permitted:
            return result

        customer = CUSTOMERS.get(normalize_customer_name(customer_name))
        if not customer:
            return decision_envelope(
                status="NOT_FOUND",
                tool_name=tool_name,
                user_context=user_context,
                reason=f"Customer not found: {customer_name}",
            )

        indicators = []
        if customer["riskRating"] == "HIGH":
            indicators.append("HIGH_CUSTOMER_RISK")
        if customer["adverseMediaCount"]:
            indicators.append("ADVERSE_MEDIA")
        if customer["highRiskCountries"]:
            indicators.append("HIGH_RISK_GEOGRAPHY")

        data = {
            "customerId": customer["customerId"],
            "customerName": customer["customerName"],
            "riskIndicators": indicators,
            "adverseMediaCount": customer["adverseMediaCount"],
            "highRiskCountries": customer["highRiskCountries"],
            "beneficialOwners": customer["beneficialOwners"],
            "recommendedAction": (
                "ENHANCED_DUE_DILIGENCE"
                if indicators
                else "STANDARD_MONITORING"
            ),
            "generatedAt": utc_now(),
        }
        return decision_envelope(
            status="SUCCESS",
            tool_name=tool_name,
            user_context=user_context,
            reason="Customer intelligence assembled",
            data=data,
            obligations=list(result.get("obligations", [])),
        )
    except Exception as exc:
        logger.exception("MCP tool failed: %s", tool_name)
        return decision_envelope(status="ERROR", tool_name=tool_name, user_context=user_context, reason=str(exc))


@mcp.tool()
def submit_compliance_escalation(
    customer_name: str,
    case_id: str,
    escalation_reason: str,
    severity: Literal["MEDIUM", "HIGH", "CRITICAL"],
    user_context: Dict[str, Any],
) -> Dict[str, Any]:
    """Escalate a KYC case to the compliance review team.

    Use when risk indicators require human compliance review.
    """
    tool_name = "submit_compliance_escalation"
    logger.info("MCP tool called: %s", tool_name)
    try:
        permitted, result = permit_or_denial(tool_name, user_context)
        if not permitted:
            return result

        customer = CUSTOMERS.get(normalize_customer_name(customer_name))
        if not customer:
            return decision_envelope(
                status="NOT_FOUND",
                tool_name=tool_name,
                user_context=user_context,
                reason=f"Customer not found: {customer_name}",
            )
        if not escalation_reason.strip():
            return decision_envelope(
                status="INVALID_REQUEST",
                tool_name=tool_name,
                user_context=user_context,
                reason="Escalation reason is required",
            )

        escalation_id = f"COMP-{next(_escalation_sequence)}"
        record = {
            "escalationId": escalation_id,
            "caseId": case_id,
            "customerId": customer["customerId"],
            "customerName": customer["customerName"],
            "severity": severity,
            "status": "SUBMITTED",
            "assignedGroup": "Compliance Review Team",
            "reason": escalation_reason.strip(),
            "submittedBy": user_context.get("userId", "unknown"),
            "submittedAt": utc_now(),
            "humanApprovalRequired": True,
        }
        ESCALATIONS[escalation_id] = record
        return decision_envelope(
            status="SUCCESS",
            tool_name=tool_name,
            user_context=user_context,
            reason="Compliance escalation submitted",
            data=record,
            obligations=list(result.get("obligations", [])) + ["require_human_review"],
        )
    except Exception as exc:
        logger.exception("MCP tool failed: %s", tool_name)
        return decision_envelope(status="ERROR", tool_name=tool_name, user_context=user_context, reason=str(exc))


@mcp.tool()
def approve_edd_review(
    case_id: str,
    decision: Literal["APPROVE", "REJECT", "REQUEST_MORE_INFORMATION"],
    approval_reference: str,
    reviewer_comments: str,
    user_context: Dict[str, Any],
) -> Dict[str, Any]:
    """Record a compliance officer's decision for enhanced due diligence.

    Use only after an authorized human compliance reviewer explicitly approves,
    rejects, or requests more information for an EDD case.
    """
    tool_name = "approve_edd_review"
    logger.info("MCP tool called: %s", tool_name)
    try:
        permitted, result = permit_or_denial(tool_name, user_context)
        if not permitted:
            return result

        if str(user_context.get("userRole", "")).upper() != "COMPLIANCE_OFFICER":
            return decision_envelope(
                status="DENIED",
                tool_name=tool_name,
                user_context=user_context,
                reason="Only a COMPLIANCE_OFFICER can record an EDD decision",
            )
        if not approval_reference.strip():
            return decision_envelope(
                status="INVALID_REQUEST",
                tool_name=tool_name,
                user_context=user_context,
                reason="A human approval reference is required",
            )

        record = {
            "caseId": case_id,
            "decision": decision,
            "approvalReference": approval_reference.strip(),
            "reviewerComments": reviewer_comments.strip(),
            "reviewedBy": user_context.get("userId", "unknown"),
            "reviewedAt": utc_now(),
            "status": "DECISION_RECORDED",
        }
        EDD_REVIEWS[case_id] = record
        return decision_envelope(
            status="SUCCESS",
            tool_name=tool_name,
            user_context=user_context,
            reason="EDD review decision recorded",
            data=record,
            obligations=list(result.get("obligations", [])) + ["immutable_audit_record"],
        )
    except Exception as exc:
        logger.exception("MCP tool failed: %s", tool_name)
        return decision_envelope(status="ERROR", tool_name=tool_name, user_context=user_context, reason=str(exc))


if __name__ == "__main__":
    mcp.run()
