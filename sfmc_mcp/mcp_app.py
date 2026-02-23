from __future__ import annotations

from pathlib import Path
import os

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from .sfmc import SfmcClient
from .tools.registry import register_tools


def _load_env_files() -> None:
    root = Path(__file__).resolve().parent

    candidates = [
        root / ".env",              # sfmc_mcp/sfmc_mcp/.env  (tu caso)
        root / "config" / ".env",
        Path.cwd() / ".env",
    ]

    for p in candidates:
        if p.exists() and p.is_file():
            load_dotenv(dotenv_path=p, override=False)
            return


def build_mcp() -> tuple[FastMCP, SfmcClient]:
    """
    Build the MCP app (FastMCP + SfmcClient) without running it.
    Safe to import from both server.py (Claude) and app.py (FastAPI).
    """
    _load_env_files()

    required = ["SFMC_CLIENT_ID", "SFMC_CLIENT_SECRET", "SFMC_AUTH_BASE_URI"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        raise RuntimeError(
            f"Missing required env vars: {missing}. Ensure .env is loaded before startup."
        )

    mcp = FastMCP("sfmc-mcp")
    sfmc = SfmcClient()
    register_tools(mcp, sfmc)
    return mcp, sfmc
