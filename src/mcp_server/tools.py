from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, Any
import logging

logger = logging.getLogger(__name__)

logger.info("MCP Tool initialized.")

from .hospitality.reservation_service import (
    get_reservation_details,
)

from .hospitality.loyalty_service import (
    get_loyalty_profile,
)

from .hospitality.refund_service import (
    check_refund_eligibility,
)


# ==========================================================
# Generic Demo Tools
# ==========================================================

def add_numbers(a: float, b: float) -> float:
    return a + b


def get_utc_time() -> str:
    return datetime.now(timezone.utc).isoformat()


def explain_text(text: str) -> str:
    return (
        f"Look {text} from existing internal knowledge "
        f"and provide a detailed explanation of it."
    )


# ==========================================================
# Hospitality Tools
# ==========================================================

def get_passenger_reservation_tool(
    passenger_name: str,
    user_context: dict,
):

    tool_name = "get_passenger_reservation_tool"

    from app.pbac import authorize_tool_access

    auth = authorize_tool_access(
        user_role=user_context["userRole"],
        agent_id=user_context["agentId"],
        tool_name=tool_name,
        user_context=user_context,
    )

    if auth["decision"] != "PERMIT":
        return {
            "status": "DENIED",
            "tool": tool_name,
            "reason": auth["reason"],
        }

    return get_reservation_details(
        passenger_name
    )


def get_passenger_loyalty_profile_tool(
    passenger_name: str,
    user_context: dict,
):

    tool_name = "get_passenger_loyalty_profile_tool"

    from app.pbac import authorize_tool_access

    auth = authorize_tool_access(
        user_role=user_context["userRole"],
        agent_id=user_context["agentId"],
        tool_name=tool_name,
        user_context=user_context,
    )

    if auth["decision"] != "PERMIT":
        return {
            "status": "DENIED",
            "tool": tool_name,
            "reason": auth["reason"],
        }

    return get_loyalty_profile(
        passenger_name
    )


def get_passenger_refund_status_tool(
    booking_reference: str,
    user_context: dict,
):

    tool_name = "get_passenger_refund_status_tool"

    from app.pbac import authorize_tool_access

    auth = authorize_tool_access(
        user_role=user_context["userRole"],
        agent_id=user_context["agentId"],
        tool_name=tool_name,
        user_context=user_context,
    )

    if auth["decision"] != "PERMIT":
        return {
            "status": "DENIED",
            "tool": tool_name,
            "reason": auth["reason"],
        }

    return check_refund_eligibility(
        booking_reference
    )


# ==========================================================
# Banking Mock Customer Data
# ==========================================================

CUSTOMERS = {

    "ABC Corp": {

        "customerId": "CUST-2026-001",
        "customerName": "ABC Corp",
        "caseId": "CASE-ABC-1001",

        "country": "Saudi Arabia",

        "riskRating": "Medium",

        "riskScore": 62,

        "kycStatus": "Approved",

        "onboardingStatus": "Active",

        "businessType":
            "Industrial Manufacturing",

        "annualRevenue":
            "USD 150 Million",
    },

    "XYZ Corp": {

        "customerId": "CUST-2026-002",
        "customerName": "XYZ Corp",
        "caseId": "CASE-XYZ-1001",

        "country": "UAE",

        "riskRating": "High",

        "riskScore": 88,

        "kycStatus": "Pending",

        "onboardingStatus": "Under Review",

        "businessType":
            "Financial Services",

        "annualRevenue":
            "USD 400 Million",
    },
}


# ==========================================================
# Banking Tool
# ==========================================================

def get_customer_risk_profile(
    customer_name: str,
    user_context: dict,
) -> Dict[str, Any]:

    tool_name = "get_customer_risk_profile_tool"

    logger.info(
        "MCP Tool get_customer_risk_profile called."
    )

    try:

        from app.pbac import authorize_tool_access

        tool_decision = authorize_tool_access(
            user_role=user_context.get(
                "userRole",
                "unknown",
            ),
            agent_id=user_context.get(
                "agentId",
                "unknown",
            ),
            tool_name=tool_name,
            user_context=user_context,
        )

        if tool_decision["decision"] != "PERMIT":

            return {

                "status": "DENIED",

                "toolGuardrail": "FAIL",

                "tool": tool_name,

                "timestamp":
                    datetime.utcnow().isoformat(),

                "reason":
                    tool_decision["reason"],

                "audit": {

                    "userId":
                        user_context.get(
                            "userId",
                            "unknown",
                        ),

                    "userRole":
                        user_context.get(
                            "userRole",
                            "unknown",
                        ),

                    "agentId":
                        user_context.get(
                            "agentId",
                            "unknown",
                        ),
                },
            }

        customer = CUSTOMERS.get(
            customer_name
        )

        if not customer:

            return {

                "status": "NOT_FOUND",

                "toolGuardrail": "PASS",

                "tool": tool_name,

                "timestamp":
                    datetime.utcnow().isoformat(),

                "reason":
                    f"Customer not found: "
                    f"{customer_name}",
            }

        return {

            "status": "SUCCESS",

            "toolGuardrail": "PASS",

            "tool": tool_name,

            "timestamp":
                datetime.utcnow().isoformat(),

            "data": customer,

            "audit": {

                "userId":
                    user_context.get(
                        "userId",
                        "unknown",
                    ),

                "userRole":
                    user_context.get(
                        "userRole",
                        "unknown",
                    ),

                "agentId":
                    user_context.get(
                        "agentId",
                        "unknown",
                    ),
            },
        }

    except Exception as ex:

        return {

            "status": "ERROR",

            "toolGuardrail": "FAIL",

            "tool": tool_name,

            "timestamp":
                datetime.utcnow().isoformat(),

            "reason": str(ex),
        }