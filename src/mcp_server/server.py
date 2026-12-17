from __future__ import annotations

import logging
from typing import Any, Dict

from mcp.server.fastmcp import FastMCP

from .tools import (
    CUSTOMERS,
    add_numbers,
    explain_text,
    get_customer_risk_profile,
    get_passenger_loyalty_profile_tool as execute_passenger_loyalty_profile,
    get_passenger_refund_status_tool as execute_passenger_refund_status,
    get_passenger_reservation_tool as execute_passenger_reservation,
    get_utc_time,
)

logger = logging.getLogger(__name__)
logger.info("MCP Server initialized.")

# IMPORTANT: stdio transport reserves stdout for JSON-RPC messages.
# Use logging to stderr only; do not use print() in this process.
mcp = FastMCP("sample-tools")


@mcp.tool()
def add_numbers_tool(a: float, b: float) -> float:
    """Add two numbers and return the result."""
    return add_numbers(a, b)


@mcp.tool()
def get_utc_time_tool() -> str:
    """Return the current UTC time in ISO-8601 format."""
    return get_utc_time()


@mcp.tool()
def explain_text_tool(text: str) -> str:
    """Prepare text for explanation using internal knowledge."""
    return explain_text(text)


@mcp.tool()
def get_customer_risk_profile_tool(
    customer_name: str,
    user_context: dict,
) -> Dict[str, Any]:
    """Retrieve a banking customer risk profile with PBAC enforcement."""
    return get_customer_risk_profile(
        customer_name=customer_name,
        user_context=user_context,
    )


@mcp.tool()
def get_passenger_reservation_tool(
    passenger_name: str,
    user_context: dict,
) -> Dict[str, Any]:
    """Retrieve approved reservation details with PBAC enforcement."""
    return execute_passenger_reservation(
        passenger_name=passenger_name,
        user_context=user_context,
    )


@mcp.tool()
def get_passenger_loyalty_profile_tool(
    passenger_name: str,
    user_context: dict,
) -> Dict[str, Any]:
    """Retrieve an approved passenger loyalty profile with PBAC enforcement."""
    return execute_passenger_loyalty_profile(
        passenger_name=passenger_name,
        user_context=user_context,
    )


@mcp.tool()
def get_passenger_refund_status_tool(
    booking_reference: str,
    user_context: dict,
) -> Dict[str, Any]:
    """Check refund eligibility with PBAC enforcement; does not execute a refund."""
    return execute_passenger_refund_status(
        booking_reference=booking_reference,
        user_context=user_context,
    )


@mcp.tool()
def get_customer_sensitive_details(
    customer_name: str,
    user_context: dict,
) -> Dict[str, Any]:
    """Retrieve sensitive customer details with PBAC obligations."""
    from app.pbac import authorize_tool_access, mask_name, mask_national_id

    tool_name = "get_customer_sensitive_details"
    auth = authorize_tool_access(
        user_role=user_context.get("userRole", "unknown"),
        agent_id=user_context.get("agentId", "unknown"),
        tool_name=tool_name,
        customer_name=customer_name,
        action="READ_SENSITIVE_DETAILS",
        user_context=user_context,
    )

    if auth["decision"] != "PERMIT":
        return {
            "status": "DENIED",
            "decision": auth,
            "message": "Access denied by PBAC policy.",
        }

    customer = CUSTOMERS.get(customer_name)
    if not customer:
        return {
            "status": "NOT_FOUND",
            "message": f"Customer not found: {customer_name}",
        }

    # These fields are optional until added to the mock customer records.
    beneficial_owner = customer.get("beneficialOwner")
    national_id = customer.get("nationalId")
    if beneficial_owner is None or national_id is None:
        return {
            "status": "NOT_AVAILABLE",
            "message": (
                "Sensitive details are not configured for this customer in "
                "the mock database."
            ),
            "customerName": customer.get("customerName", customer_name),
        }

    if "maskPII" in auth.get("obligations", []):
        beneficial_owner = mask_name(beneficial_owner)
        national_id = mask_national_id(national_id)

    return {
        "status": "SUCCESS",
        "decision": auth,
        "data": {
            "customerName": customer["customerName"],
            "beneficialOwner": beneficial_owner,
            "nationalId": national_id,
        },
    }


def run() -> None:
    """Run the MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    run()
