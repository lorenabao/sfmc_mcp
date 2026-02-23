from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from ..sfmc import SfmcClient

from .data_extensions import register_data_extension_tools
from .journeys import register_journey_tools
from .journeys_readiness import register_journey_readiness_tools


def register_tools(mcp: FastMCP, sfmc: SfmcClient) -> None:
    register_data_extension_tools(mcp, sfmc)
    register_journey_tools(mcp, sfmc)
    register_journey_readiness_tools(mcp, sfmc)
