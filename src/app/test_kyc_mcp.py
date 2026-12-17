"""End-to-end stdio tests for kyc_mcp_server.py.

Run:
    MCP_DEMO_AUTHZ_MODE=local python test_kyc_mcp.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = Path(__file__).with_name("kyc_mcp_server.py")

ANALYST = {
    "userId": "sarah.analyst@mybank.com",
    "userRole": "KYC_ANALYST",
    "department": "compliance",
    "caseAssignment": "HIGH_RISK_CASES",
    "purposeOfUse": "KYC_REVIEW",
    "agentId": "spiffe://mybank.com/agent/kyc-review",
}

BRANCH_USER = {
    **ANALYST,
    "userId": "branch.user@mybank.com",
    "userRole": "BRANCH_USER",
}

COMPLIANCE_OFFICER = {
    **ANALYST,
    "userId": "compliance.officer@mybank.com",
    "userRole": "COMPLIANCE_OFFICER",
}


def as_json(result):
    if getattr(result, "structuredContent", None):
        return result.structuredContent
    texts = [item.text for item in result.content if hasattr(item, "text")]
    combined = "\n".join(texts)
    try:
        return json.loads(combined)
    except json.JSONDecodeError:
        return combined


async def call(session, tool_name, arguments):
    print(f"\n===== {tool_name} =====")
    result = await session.call_tool(tool_name, arguments=arguments)
    parsed = as_json(result)
    print(json.dumps(parsed, indent=2) if isinstance(parsed, (dict, list)) else parsed)
    return parsed


async def main():
    environment = os.environ.copy()
    environment["MCP_DEMO_AUTHZ_MODE"] = "local"
    environment.setdefault("EXPECTED_SPIFFE_ID", "spiffe://mybank.com/agent/kyc-review")

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER)],
        env=environment,
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("Registered tools:", [tool.name for tool in tools.tools])

            await call(session, "get_customer_risk_profile", {
                "customer_name": "ABC Corp",
                "user_context": ANALYST,
            })
            await call(session, "create_kyc_case", {
                "customer_name": "ABC Corp",
                "investigation_reason": "High-risk profile requires refreshed due diligence",
                "priority": "HIGH",
                "user_context": ANALYST,
            })
            await call(session, "screen_customer_sanctions", {
                "customer_name": "ABC Corp",
                "screening_reason": "Periodic KYC refresh",
                "user_context": ANALYST,
            })
            await call(session, "get_customer_intelligence", {
                "customer_name": "ABC Corp",
                "user_context": ANALYST,
            })
            await call(session, "submit_compliance_escalation", {
                "customer_name": "ABC Corp",
                "case_id": "CASE-ABC-1001",
                "escalation_reason": "Potential sanctions match and adverse media",
                "severity": "HIGH",
                "user_context": ANALYST,
            })
            await call(session, "approve_edd_review", {
                "case_id": "CASE-ABC-1001",
                "decision": "APPROVE",
                "approval_reference": "HUMAN-APPROVAL-2026-001",
                "reviewer_comments": "Evidence reviewed and EDD approved",
                "user_context": COMPLIANCE_OFFICER,
            })

            # Negative test: branch user must not create a case.
            await call(session, "create_kyc_case", {
                "customer_name": "ABC Corp",
                "investigation_reason": "Unauthorized branch attempt",
                "priority": "HIGH",
                "user_context": BRANCH_USER,
            })


if __name__ == "__main__":
    asyncio.run(main())
