from __future__ import annotations

import os
print("CONFIG FILE LOADED", flush=True)

from dataclasses import dataclass

from dotenv import load_dotenv

def env_bool(
    name: str,
    default: bool = False,
) -> bool:

    value = os.getenv(
        name,
        str(default),
    )

    return str(value).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }

@dataclass(frozen=True)
class Settings:
    provider: str
    hf_api_key: str
    hf_base_url: str
    hf_model: str
    google_api_key: str
    google_base_url: str
    google_model: str
    github_token: str
    github_base_url: str
    github_model: str
    ollama_base_url: str
    ollama_model: str
    temperature: float
    timeout_seconds: int
    rag_enabled: bool
    rag_source_file: str
    rag_db_dir: str
    rag_embedding_model: str
    rag_top_k: int
    rag_chunk_size: int
    rag_chunk_overlap: int
    mcp_server_url: str
    opa_url: str
    opa_package: str
    opa_timeout: int
    opa_fail_closed: bool
    spiffe_enabled: str
    expected_spiffe_id: str
    spifee_endpoint_socket: str
    iam_provider: str
    app_base_url: str
    post_logout_redirect_uri: str
    pingam_server_metadata_url: str
    pingam_client_id: str
    pingam_client_secret: str
    pingam_scope: str
    keycloak_base_url: str
    keycloak_realm: str
    keycloak_server_metadata_url: str
    keycloak_scope: str
    keycloak_banking_client_id: str
    keycloak_banking_client_secret: str
    keycloak_banking_redirect_uri: str
    keycloak_hospitality_client_id: str
    keycloak_hospitality_client_secret: str
    keycloak_hospitality_redirect_uri: str
    keycloak_client_auth_mode: str
    spire_agent_binary: str
    spiffe_workload_api_socket: str
    keycloak_spiffe_audience: str
    keycloak_banking_spiffe_id: str
    keycloak_hospitality_spiffe_id: str



def load_settings() -> Settings:
    load_dotenv()
    provider = os.getenv("LLM_PROVIDER", "google").strip().lower()
    if provider not in {"huggingface", "google", "github", "ollama"}:
        raise ValueError("LLM_PROVIDER must be one of 'huggingface', 'google', 'github', or 'ollama'.")

    temperature = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    timeout_seconds = int(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
    rag_enabled = os.getenv("RAG_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
    rag_top_k = int(os.getenv("RAG_TOP_K", "3"))
    rag_chunk_size = int(os.getenv("RAG_CHUNK_SIZE", "700"))
    rag_chunk_overlap = int(os.getenv("RAG_CHUNK_OVERLAP", "100"))
    opa_url = str(os.getenv("OPA_URL", "http://localhost:8181"))
    opa_timeout = int(os.getenv("OPA_TIMEOUT", "5"))
    opa_fail_closed = bool(os.getenv("OPA_FAIL_CLOSED", "true"))
    opa_package = str(os.getenv("OPA_PACKAGE", "pbac"))
    spiffe_enabled = str(os.getenv("SPIFFE_ENABLED", "true"))
    expected_spiffe_id = str(os.getenv("EXPECTED_SPIFFE_ID", "spiffe://mybank.com/agent/kyc-review"))
    spifee_endpoint_socket = str(os.getenv("SPIFFE_ENDPOINT_SOCKET", "unix:///tmp/spire-agent/public/api.sock"))
    iam_provider = str(os.getenv("IAM_PROVIDER","pingam").strip().lower())

    if iam_provider not in {
        "pingam",
        "keycloak",
    }:
        raise ValueError(
            "IAM_PROVIDER must be either "
            "'pingam' or 'keycloak'."
        )

    keycloak_base_url = str(os.getenv("KEYCLOAK_BASE_URL","http://localhost:8085",).rstrip("/"))
    keycloak_realm = str(os.getenv("KEYCLOAK_REALM", "agentic-demo"))
    default_keycloak_metadata = str(f"{keycloak_base_url}"f"/realms/{keycloak_realm}"f"/.well-known/openid-configuration")
    keycloak_client_auth_mode=os.getenv("KEYCLOAK_CLIENT_AUTH_MODE","secret").strip().lower(),
    spire_agent_binary=os.getenv("SPIRE_AGENT_BINARY", "/home/mydir/spire/spire-1.12.4/bin/spire-agent"),
    spiffe_workload_api_socket=os.getenv("SPIFFE_WORKLOAD_API_SOCKET","/tmp/spire-agent/public/api.sock"),
    keycloak_spiffe_audience=os.getenv(
        "KEYCLOAK_SPIFFE_AUDIENCE",
        (
            "http://localhost:8085"
            "/realms/agentic-demo"
        )
    ),

    keycloak_banking_spiffe_id=os.getenv(
        "KEYCLOAK_BANKING_SPIFFE_ID",
        (
            "spiffe://mybank.com"
            "/oauth/banking-portal"
        )
    ),

    keycloak_hospitality_spiffe_id=os.getenv(
        "KEYCLOAK_HOSPITALITY_SPIFFE_ID",
        (
            "spiffe://mybank.com"
            "/oauth/hospitality-portal"
        )
    )
    return Settings(
        provider=provider,
        hf_api_key=os.getenv("HF_API_KEY", ""),
        hf_base_url=os.getenv("HF_BASE_URL", "https://router.huggingface.co/v1"),
        hf_model=os.getenv("HF_MODEL", "meta-llama/Meta-Llama-3.1-8B-Instruct"),
        github_token=os.getenv("GITHUB_TOKEN", ""),
        github_base_url=os.getenv("GITHUB_BASE_URL", "https://models.github.ai/inference"),
        github_model=os.getenv("GITHUB_MODEL", "meta/Llama-4-Scout-17B-16E-Instruct"),
        google_api_key=os.getenv("GOOGLE_API_KEY", ""),
        google_base_url=os.getenv("GOOGLE_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai"),
        google_model=os.getenv("GOOGLE_MODEL", "gemini-2.5-flash"),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:3b-instruct"),
        temperature=temperature,
        timeout_seconds=timeout_seconds,
        rag_enabled=rag_enabled,
        rag_source_file=os.getenv("RAG_SOURCE_FILE", "data/sensitive.txt"),
        rag_db_dir=os.getenv("RAG_DB_DIR", "data/vector_db_google"),
        rag_embedding_model=os.getenv("RAG_EMBEDDING_MODEL", ""),
        rag_top_k=rag_top_k,
        rag_chunk_size=rag_chunk_size,
        rag_chunk_overlap=rag_chunk_overlap,
        mcp_server_url=os.getenv("MCP_SERVER_URL", ""),
        opa_url=os.getenv("OPA_URL", "http://localhost:8181"),
        opa_timeout=os.getenv("OPA_TIMEOUT", "5"),
        opa_fail_closed=os.getenv("OPA_FAIL_CLOSED", "true"),
        opa_package=os.getenv("OPA_PACKAGE", "pbac"),
        spiffe_enabled=os.getenv("SPIFFE_ENABLED", "true"),
        expected_spiffe_id=os.getenv("EXPECTED_SPIFFE_ID", "spiffe://mybank.com/agent/kyc-review"),
        spifee_endpoint_socket=os.getenv("SPIFFE_ENDPOINT_SOCKET", "unix:///tmp/spire-agent/public/api.sock"),
        iam_provider=iam_provider,

        app_base_url=os.getenv(
            "APP_BASE_URL",
            "http://mybank.com:9001",
        ).rstrip("/"),

        post_logout_redirect_uri=os.getenv(
            "POST_LOGOUT_REDIRECT_URI",
            "http://mybank.com:9001/login",
        ),
        pingam_server_metadata_url=os.getenv(
            "PINGAM_SERVER_METADATA_URL",
            "",
        ),

        pingam_client_id=os.getenv(
            "PINGAM_CLIENT_ID",
            "",
        ),

        pingam_client_secret=os.getenv(
            "PINGAM_CLIENT_SECRET",
            "",
        ),

        pingam_scope=os.getenv(
            "PINGAM_SCOPE",
            "openid profile email",
        ),
        keycloak_base_url=keycloak_base_url,

        keycloak_realm=keycloak_realm,

        keycloak_server_metadata_url=os.getenv(
            "KEYCLOAK_SERVER_METADATA_URL",
            default_keycloak_metadata,
        ),

        keycloak_scope=os.getenv(
            "KEYCLOAK_SCOPE",
            "openid profile email agentic-context",
        ),
        keycloak_banking_client_id=os.getenv(
            "KEYCLOAK_BANKING_CLIENT_ID",
            "banking-agentic-web",
        ),

        keycloak_banking_client_secret=os.getenv(
            "KEYCLOAK_BANKING_CLIENT_SECRET",
            "",
        ),

        keycloak_banking_redirect_uri=os.getenv(
            "KEYCLOAK_BANKING_REDIRECT_URI",
            (
                "http://mybank.com:9001"
                "/oidc/callback/banking"
            ),
        ),
        keycloak_hospitality_client_id=os.getenv(
            "KEYCLOAK_HOSPITALITY_CLIENT_ID",
            "hospitality-agentic-web",
        ),

        keycloak_hospitality_client_secret=os.getenv(
            "KEYCLOAK_HOSPITALITY_CLIENT_SECRET",
            "",
        ),

        keycloak_hospitality_redirect_uri=os.getenv(
            "KEYCLOAK_HOSPITALITY_REDIRECT_URI",
            (
                "http://mybank.com:9001"
                "/oidc/callback/hospitality"
            ),
        ),
        keycloak_client_auth_mode=os.getenv("KEYCLOAK_CLIENT_AUTH_MODE","secret").strip().lower(),
        spire_agent_binary=os.getenv("SPIRE_AGENT_BINARY", "/home/mydir/spire/spire-1.12.4/bin/spire-agent"),
        spiffe_workload_api_socket=os.getenv("SPIFFE_WORKLOAD_API_SOCKET","/tmp/spire-agent/public/api.sock"),
        keycloak_spiffe_audience=os.getenv(
            "KEYCLOAK_SPIFFE_AUDIENCE",
            (
                "http://localhost:8085"
                "/realms/agentic-demo"
            )
        ),

        keycloak_banking_spiffe_id=os.getenv(
            "KEYCLOAK_BANKING_SPIFFE_ID",
            (
                "spiffe://mybank.com"
                "/oauth/banking-portal"
            )
        ),

        keycloak_hospitality_spiffe_id=os.getenv(
            "KEYCLOAK_HOSPITALITY_SPIFFE_ID",
            (
                "spiffe://mybank.com"
                "/oauth/hospitality-portal"
            )
        )
    )
def validate_iam_settings(
    settings: Settings,
) -> None:

    if settings.iam_provider == "keycloak":

        if settings.keycloak_client_auth_mode not in {
            "secret",
            "spiffe",
        }:
            raise ValueError(
                "KEYCLOAK_CLIENT_AUTH_MODE must be "
                "'secret' or 'spiffe'."
            )

        if settings.keycloak_client_auth_mode == "spiffe":

            spiffe_missing = [
                name
                for name, value in {
                    "SPIRE_AGENT_BINARY":
                        settings.spire_agent_binary,

                    "SPIFFE_WORKLOAD_API_SOCKET":
                        settings.spiffe_workload_api_socket,

                    "KEYCLOAK_SPIFFE_AUDIENCE":
                        settings.keycloak_spiffe_audience,

                    "KEYCLOAK_BANKING_SPIFFE_ID":
                        settings.keycloak_banking_spiffe_id,

                    "KEYCLOAK_HOSPITALITY_SPIFFE_ID":
                        settings.keycloak_hospitality_spiffe_id,
                }.items()
                if not value
            ]

            if spiffe_missing:
                raise ValueError(
                    "Missing SPIFFE client authentication "
                    "configuration: "
                    + ", ".join(spiffe_missing)
                )
    if settings.iam_provider == "pingam":

        missing = [
            name
            for name, value in {
                "PINGAM_SERVER_METADATA_URL":
                    settings.pingam_server_metadata_url,

                "PINGAM_CLIENT_ID":
                    settings.pingam_client_id,

                "PINGAM_CLIENT_SECRET":
                    settings.pingam_client_secret,
            }.items()
            if not value
        ]

    else:

        missing = [
            name
            for name, value in {
                "KEYCLOAK_SERVER_METADATA_URL":
                    settings.keycloak_server_metadata_url,

                "KEYCLOAK_BANKING_CLIENT_ID":
                    settings.keycloak_banking_client_id,

                "KEYCLOAK_BANKING_CLIENT_SECRET":
                    settings.keycloak_banking_client_secret,

                "KEYCLOAK_HOSPITALITY_CLIENT_ID":
                    settings.keycloak_hospitality_client_id,

                "KEYCLOAK_HOSPITALITY_CLIENT_SECRET":
                    settings.keycloak_hospitality_client_secret,
            }.items()
            if not value
        ]

    if missing:
        raise ValueError(
            "Missing IAM configuration: "
            + ", ".join(missing)
        )
