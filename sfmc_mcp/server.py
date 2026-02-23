from __future__ import annotations

from .mcp_app import build_mcp

mcp, _sfmc = build_mcp()

if __name__ == "__main__":
    mcp.run()
