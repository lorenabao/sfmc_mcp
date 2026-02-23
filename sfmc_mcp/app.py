from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .mcp_app import build_mcp
from .studio.explain import explain_with_ollama
from .studio.chat import answer_with_tools
from .studio.mcp_normalize import normalize_mcp_result


mcp, sfmc = build_mcp()

app = FastAPI(title="SFMC MCP Studio")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # dev local
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/tools")
async def tools():
    data = await mcp.list_tools()
    if isinstance(data, dict) and "tools" in data and isinstance(data["tools"], list):
        return {"tools": data["tools"]}
    if isinstance(data, list):
        return {"tools": data}
    return {"tools": []}


class RunRequest(BaseModel):
    tool: str
    args: dict[str, Any] = {}


@app.post("/run")
async def run_tool(req: RunRequest):
    try:
        res = await mcp.call_tool(req.tool, req.args)
        return normalize_mcp_result(res)
    except AttributeError:
        res = await mcp._call_tool(req.tool, req.args)  # type: ignore[attr-defined]
        return normalize_mcp_result(res)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class ExplainRequest(BaseModel):
    tool: str
    args: Any
    result: Any


@app.post("/explain")
async def explain(req: ExplainRequest):
    try:
        text = await explain_with_ollama(req.tool, req.args, req.result)
    except httpx.ConnectError:
        raise HTTPException(status_code=503, detail="Cannot reach Ollama at localhost:11434. Is Ollama running?")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ollama error: {e}")

    return {
        "meta": None,
        "content": [{"type": "text", "text": text, "annotations": None, "meta": None}],
        "structuredContent": None,
        "isError": False,
    }


class ChatRequest(BaseModel):
    message: str


@app.post("/chat")
async def chat(req: ChatRequest):
    msg = (req.message or "").strip()
    if not msg:
        raise HTTPException(status_code=400, detail="message is required")

    tools_payload = await mcp.list_tools()
    if isinstance(tools_payload, dict) and isinstance(tools_payload.get("tools"), list):
        tools_raw = tools_payload["tools"]
    elif isinstance(tools_payload, list):
        tools_raw = tools_payload
    else:
        tools_raw = []

    async def tool_runner(tool_name: str, args: dict[str, Any]):
        try:
            res = await mcp.call_tool(tool_name, args)
            return normalize_mcp_result(res)
        except AttributeError:
            res = await mcp._call_tool(tool_name, args)  # type: ignore[attr-defined]
            return normalize_mcp_result(res)

    try:
        out = await answer_with_tools(msg, tools_raw, tool_runner=tool_runner)
        return {"answer": out["answer"], "used_tools": out["used_tools"]}
    except httpx.ConnectError:
        raise HTTPException(status_code=503, detail="Cannot reach Ollama at localhost:11434. Is Ollama running?")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Chat error: {e}")
