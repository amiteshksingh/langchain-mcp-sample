from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from .config import Settings


logger = logging.getLogger(__name__)


@asynccontextmanager
async def open_mcp_session(
    settings: Settings,
) -> AsyncGenerator:

    """
    Open an MCP client session.

    Supported transports:

    1. Streamable HTTP when mcp_server_url is configured.
    2. Local stdio subprocess when no remote URL is configured.
    """

    from mcp import (
        ClientSession,
        StdioServerParameters,
    )

    from mcp.client.stdio import (
        stdio_client,
    )

    from mcp.client.streamable_http import (
        streamable_http_client,
    )

    # ======================================================
    # REMOTE MCP SERVER
    # ======================================================

    if settings.mcp_server_url:

        logger.info(
            "Connecting to external MCP server at %s",
            settings.mcp_server_url,
        )

        try:

            async with streamable_http_client(
                settings.mcp_server_url
            ) as (
                read_stream,
                write_stream,
                _,
            ):

                async with ClientSession(
                    read_stream,
                    write_stream,
                ) as session:

                    logger.info(
                        "Initializing remote MCP session"
                    )

                    await session.initialize()

                    tools_response = (
                        await session.list_tools()
                    )

                    tool_names = [
                        tool.name
                        for tool
                        in tools_response.tools
                    ]

                    logger.info(
                        "Remote MCP session initialized. "
                        "Available tools: %s",
                        tool_names,
                    )

                    yield session

                    # Required so execution does not fall
                    # through to the stdio configuration.
                    return

        except Exception:

            logger.exception(
                "Failed to open remote MCP session"
            )

            raise

    # ======================================================
    # LOCAL STDIO MCP SERVER
    # ======================================================

    repo_root = Path(
        __file__
    ).resolve().parents[2]

    source_root = repo_root / "src"

    # Start with the current environment. Do not replace it.
    #
    # The MCP subprocess requires inherited values such as:
    #
    # PATH
    # SPIFFE_ENDPOINT_SOCKET
    # OPA_URL
    # OPA_ENABLED
    # project environment variables
    #
    server_environment = os.environ.copy()

    existing_python_path = (
        server_environment.get(
            "PYTHONPATH",
            "",
        )
    )

    python_path_entries = [
        str(source_root),
    ]

    if existing_python_path:

        python_path_entries.append(
            existing_python_path
        )

    server_environment["PYTHONPATH"] = (
        os.pathsep.join(
            python_path_entries
        )
    )

    logger.info(
        "Starting local MCP stdio server"
    )

    logger.info(
        "MCP Python executable: %s",
        sys.executable,
    )

    logger.info(
        "MCP module: mcp_server.server"
    )

    logger.info(
        "MCP working directory: %s",
        repo_root,
    )

    logger.info(
        "MCP PYTHONPATH: %s",
        server_environment["PYTHONPATH"],
    )

    logger.info(
        "MCP SPIFFE_ENDPOINT_SOCKET: %s",
        server_environment.get(
            "SPIFFE_ENDPOINT_SOCKET",
            "<not configured>",
        ),
    )

    server = StdioServerParameters(
        command=sys.executable,
        args=[
            "-u",
            "-m",
            "mcp_server.server",
        ],
        env=server_environment,
        cwd=str(repo_root),
    )

    try:

        async with stdio_client(
            server
        ) as (
            read_stream,
            write_stream,
        ):

            async with ClientSession(
                read_stream,
                write_stream,
            ) as session:

                logger.info(
                    "Initializing local MCP session"
                )

                await session.initialize()

                tools_response = (
                    await session.list_tools()
                )

                tool_names = [
                    tool.name
                    for tool
                    in tools_response.tools
                ]

                logger.info(
                    "Local MCP session initialized. "
                    "Available tools: %s",
                    tool_names,
                )

                yield session

    except BaseExceptionGroup as exception_group:

        logger.error(
            "MCP subprocess task group failed"
        )

        for index, exception in enumerate(
            exception_group.exceptions,
            start=1,
        ):

            logger.error(
                "MCP subprocess exception %s: %r",
                index,
                exception,
            )

        raise

    except Exception:

        logger.exception(
            "Failed to open local MCP session"
        )

        raise