from mcp.server.fastmcp import FastMCP

from ..sfmc import SfmcClient
from .common import ok


def register_core_tools(mcp: FastMCP, sfmc: SfmcClient) -> None:
    @mcp.tool()
    async def ping_sfmc() -> dict:
        """
        Validate SFMC Server-to-Server auth.
        Returns only safe instance info (no PII, no secrets).
        """
        s = await sfmc.session()
        return ok(
            "ping_sfmc",
            {
                "rest_instance_url_present": bool(s.rest_instance_url),
                "soap_instance_url_present": bool(s.soap_instance_url),
                "token_expires_at_unix": int(s.expires_at),
            },
        )
