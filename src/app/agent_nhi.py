from __future__ import annotations

import subprocess
import re
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class WorkloadIdentity:

    spiffe_id: str

    valid_after: str

    valid_until: str


def _trace(
    trace_fn: Optional[Callable[[str], None]],
    message: str
):

    if trace_fn:

        trace_fn(message)


def authenticate_agent_workload(

    expected_spiffe_id: str,

    trace_fn: Optional[Callable[[str], None]] = None

) -> WorkloadIdentity:

    _trace(
        trace_fn,
        "[STEP 3] AI AGENT WORKLOAD ATTESTATION"
    )
    _trace(
        trace_fn,
        "---- Description ----"
    )
    _trace(
        trace_fn,
        "The AI Agent workload (The Unix process running LangChain) attests itself with SPIRE to obtain its X.509-SVID (SPIFFE Verifiable Identity Document) for secure communication with other services.\n"
        "The attestation process involves the AI Agent invoking the SPIRE Agent to fetch its X.509-SVID from the SPIRE Workload API, which contains its SPIFFE ID and validity period.\n"
        "The AI Agent then verifies that the obtained SPIFFE ID matches the AI Agent's SPIFFE ID. If the SPIFFE ID matches, the AI Agent is considered attested and can securely communicate with other services.\n"
        "The attestation process is crucial for establishing trust and secure communication between the AI Agent and other services in the system. This attestation process also dynamically provides the rotating certificate and trust bundles, to securely connect with enterprise MCP server, RAG DB or APIs via mTLS"
    )
    _trace(
        trace_fn,
        "---- End ----"
    )
    _trace(
        trace_fn,
        "===== AI AGENT WORKLOAD ATTESTATION ====="
    )
    _trace(
        trace_fn,
        "[NHI AUTH] Fetching X.509-SVID from SPIRE Workload API"
    )

    try:
        SPIRE_AGENT_CMD = (
            "/home/mydir/spire/spire-1.12.4/bin/spire-agent"
        )
        result = subprocess.run(

            [
                SPIRE_AGENT_CMD,
                "api",
                "fetch",
                "x509"
            ],

            capture_output=True,

            text=True,

            check=True
        )

    except Exception as ex:

        raise RuntimeError(
            f"Unable to retrieve SPIFFE identity: {ex}"
        )

    output = result.stdout

    _trace(
        trace_fn,
        "[NHI AUTH] Successfully contacted SPIRE Agent"
    )

    pattern = re.compile(

        r"SPIFFE ID:\s+([^\n]+).*?"
        r"SVID Valid After:\s+([^\n]+).*?"
        r"SVID Valid Until:\s+([^\n]+)",

        re.S
    )

    matches = list(
        pattern.finditer(output)
    )

    if not matches:

        raise RuntimeError(
            "No workload identities found"
        )

    for match in matches:

        spiffe_id = match.group(1).strip()

        valid_after = (
            match.group(2).strip()
        )

        valid_until = (
            match.group(3).strip()
        )

        _trace(
            trace_fn,
            f"[NHI AUTH] Found SPIFFE ID: {spiffe_id}"
        )

        if spiffe_id == expected_spiffe_id:

            
            _trace(
                trace_fn,
                f"[NHI AUTH] SVID valid until (10 mins valid after issuance): {valid_until}"
            )

            _trace(
                trace_fn,
                "[NHI AUTH SUCCESS] AI Agent workload is attested and can securely communicate with other services."
            )

            return WorkloadIdentity(

                spiffe_id=spiffe_id,

                valid_after=valid_after,

                valid_until=valid_until
            )

    raise RuntimeError(

        f"Expected SPIFFE ID not found: "
        f"{expected_spiffe_id}"
    )