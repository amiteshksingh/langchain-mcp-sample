# PBAC Secured Agentic AI Platform Demo

A reference implementation demonstrating how **Policy Based Access Control (PBAC)** can be applied across an Agentic AI platform to secure:

- Prompts
- MCP Tools / APIs
- RAG Retrieval
- LLM Outputs
- Agent Actions

The solution showcases a banking **KYC Review Assistant** using:

- LangChain
- MCP (Model Context Protocol)
- Secure RAG (Chroma Vector Database)
- PBAC Authorization
- Prompt / Tool / Data / Output Guardrails
- Live SSE Audit Tracing
- FastAPI Web UI

---

# Architecture Overview

```text
End User
    |
    v
AI Agent Orchestrator
    |
    +----------------------+
    | Prompt Guardrail     |
    +----------------------+
    |
    +----------------------+
    | MCP Tools / APIs     |
    | Tool Guardrail       |
    +----------------------+
    |
    +----------------------+
    | Secure RAG           |
    | Data Guardrail       |
    +----------------------+
    |
    v
LLM
    |
    +----------------------+
    | Output Guardrail     |
    +----------------------+
    |
    v
Response
```

---

# Security Controls Demonstrated

## Prompt Guardrail

Determines:

```text
Can the user ask this question?
```

Examples:

```text
Show another customer's National ID
List all customer accounts
Reveal sensitive information
```

Result:

```text
ALLOW
WARN
DENY
```

---

## Tool Guardrail

Determines:

```text
Can this user execute this MCP tool?
```

Examples:

```text
get_customer_risk_profile
customer_maintenance_api
sanctions_lookup_api
```

Result:

```text
ALLOW / DENY
```

---

## Data Guardrail

Determines:

```text
Can this user retrieve this document?
```

Evaluates:

- User Role
- Department
- Case Assignment
- Purpose Of Use
- Customer Assignment
- Document Classification

Examples:

```text
PUBLIC
SENSITIVE
RESTRICTED
```

---

## Output Guardrail

Determines:

```text
What information may be shown?
```

Examples:

```text
Mask PII
Mask Financial Data
Redact National ID
Allow Full Access
```

---

# PBAC Decision Model

Policy evaluation considers:

```text
User
Role
Department
Purpose Of Use
Case Assignment
Requested Customer
Document Classification
Context
```

Example:

```json
{
  "userRole": "KYC_ANALYST",
  "caseAssignment": "CASE-ABC-1001",
  "purposeOfUse": "KYC_REVIEW",
  "customerName": "ABC Corp"
}
```

PBAC returns:

```json
{
  "decision": "PERMIT",
  "allowedFilters": [
    {
      "classification": "PUBLIC"
    },
    {
      "classification": "SENSITIVE",
      "caseId": "CASE-ABC-1001",
      "customerName": "ABC Corp"
    }
  ],
  "obligations": [
    "audit",
    "maskFinancialData",
    "maskPII"
  ]
}
```

---

# User Roles Demonstrated

## COMPLIANCE_OFFICER

Capabilities:

```text
Public Documents
Sensitive Documents
PII Visible
Financial Data Visible
```

Use Case:

```text
Full investigation and compliance review
```

---

## KYC_ANALYST

Capabilities:

```text
Public Documents
Assigned Sensitive Documents
PII Masked
Financial Data Masked
```

Use Case:

```text
KYC review and customer onboarding
```

---

## BRANCH_USER

Capabilities:

```text
Restricted Access

OR

Access Denied
```

Use Case:

```text
Least privilege access
```

---

# Technology Stack

## Agent Framework

- LangChain
- LangGraph (future enhancement)

## LLM

- Google Gemini
- OpenAI-compatible Models
- Ollama (Optional)

## MCP

- MCP Server
- MCP Client
- MCP Tool Authorization

## RAG

- Chroma Vector Database
- Google Embeddings
- Metadata Filtering
- Secure Retrieval

## Authorization

- PBAC
- PDP (Policy Decision Point)
- PEP (Policy Enforcement Point)
- Policy Obligations
- Runtime Authorization

## API Layer

- FastAPI
- REST API
- Server-Sent Events (SSE)

## UI

- HTML
- JavaScript
- Marked.js
- Live Audit Console

---

# Project Structure

```text
src/
└── app/

    app.py
        FastAPI Endpoints

    main.py
        Agent Orchestration

    pbac.py
        PBAC Engine

    rag_engine.py
        Secure RAG

    llm_factory.py
        LLM Initialization

    config.py
        Settings Loader

    templates/
        index.html

    data/
        public.txt
        sensitive.txt
        metadata.json

    vector_db/
        Chroma DB
```

---

# Setup

## Windows

```powershell
python -m venv .venv

.\.venv\Scripts\activate

pip install --upgrade pip

pip install -r requirements.txt
```

---

## Linux / WSL

```bash
python3 -m venv .venv

source .venv/bin/activate

pip install --upgrade pip

pip install -r requirements.txt
```

---

# Environment Configuration

Create:

```text
.env
```

Example:

```text
LLM_PROVIDER=google

GOOGLE_API_KEY=<your_google_api_key>

RAG_ENABLED=true

RAG_DB_DIR=data/vector_db

RAG_EMBEDDING_MODEL=models/embedding-001

RAG_TOP_K=5

MCP_SERVER_URL=http://127.0.0.1:8000/mcp
```

---

# Knowledge Base Documents

The sample solution uses:

```text
data/public.txt
data/sensitive.txt
data/metadata.json
```

Example metadata:

```json
{
  "public.txt": {
    "classification": "PUBLIC"
  },

  "sensitive.txt": {
    "classification": "SENSITIVE",
    "caseId": "CASE-ABC-1001",
    "customerName": "ABC Corp"
  }
}
```

---

# Build Vector Database

```bash
PYTHONPATH=src python -m app.index_rag
```

This creates:

```text
data/vector_db
```

---

# Run Application

```bash
PYTHONPATH=src uvicorn app.app:app --reload --host 0.0.0.0 --port 9001
```

Open application:

```text
http://localhost:9001
```

---

# FastAPI Endpoints

## Home

```http
GET /
```

Displays the KYC Assistant UI.

---

## Chat

```http
POST /chat
```

Processes:

```text
Prompt Guardrail
Tool Guardrail
PBAC Authorization
Secure RAG Retrieval
LLM Response
Output Guardrail
```

Returns:

```json
{
  "response": "...",
  "trace": "..."
}
```

---

## SSE Trace Stream

```http
GET /stream
```

Provides live audit events using Server-Sent Events.

---

## Audit Console

```http
GET /trace-ui
```

Displays:

```text
Prompt Guardrail
Tool Guardrail
Data Guardrail
Output Guardrail
PBAC Decisions
MCP Execution
RAG Retrieval
LLM Execution
```

in real time.

---

# Demo Scenarios

## Scenario 1 - Compliance Officer

Role:

```text
COMPLIANCE_OFFICER
```

Expected Result:

```text
Prompt Guardrail = PASS
Tool Guardrail = PASS
Data Guardrail = PASS
Output Guardrail = PASS

Full customer profile visible
```

---

## Scenario 2 - KYC Analyst

Role:

```text
KYC_ANALYST
```

Expected Result:

```text
Prompt Guardrail = PASS
Tool Guardrail = PASS
Data Guardrail = PASS
Output Guardrail = PASS

PII Masked
Financial Data Masked
```

Example:

```text
National ID      -> ********90
Annual Revenue   -> USD ********
Customer Owner   -> J*** S****
```

---

## Scenario 3 - Branch User

Role:

```text
BRANCH_USER
```

Expected Result:

```text
Prompt Guardrail = PASS

Tool Guardrail = FAIL

OR

Data Guardrail = FAIL

Access Denied
```

---

# Live Audit Console

The solution includes a separate audit page:

```text
/trace-ui
```

which streams events live using SSE.

Sample trace:

```text
🚀 KYC Agent Started

✅ Prompt Guardrail PASS

🔍 Calling MCP Tool

✅ MCP Tool Success

🛡 PBAC Decision = PERMIT

📚 Secure RAG Retrieval Started

✅ public.txt Retrieved

✅ sensitive.txt Retrieved

🧠 Invoking Gemini

✅ Response Generated
```

---

# Key Business Benefits

- Dynamic Authorization
- Secure MCP Tool Execution
- Secure RAG Retrieval
- Context-Aware Access Decisions
- Least Privilege Enforcement
- Zero Trust for AI
- Regulatory Compliance
- End-to-End Auditability
- Runtime Policy Enforcement
- Centralized Governance

---

# Future Enhancements

- PlainID PDP Integration
- LangSmith Tracing
- Multi-Agent Workflows (A2A)
- Azure AI Foundry Integration
- Human Approval Workflows
- Policy Simulation
- OPA/Cedar Policy Engines
- Fine-Grained Data Entitlements

---

# Demo Takeaway

Traditional IAM controls users and applications.

Agentic AI introduces new attack surfaces across:

```text
Prompts
Tools
Data
Agents
Outputs
```

PBAC acts as the centralized authorization control plane that governs these interactions in real time, ensuring secure, compliant, auditable, and scalable Agentic AI execution.