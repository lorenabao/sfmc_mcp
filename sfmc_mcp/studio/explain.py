from __future__ import annotations

import json
import os
from typing import Any

import httpx


def _safe_json(obj: Any, max_chars: int = 12000) -> str:
    """
    Serialize tool output defensively, capped to avoid huge prompts.
    """
    try:
        s = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    except Exception:
        s = str(obj)
    if len(s) > max_chars:
        return s[:max_chars] + "\n... [truncated]"
    return s


def _build_prompt(tool: str, args: Any, result: Any) -> str:
    # Enterprise-safe: remind the model to stay metadata-only and avoid values/PII.
    return (
        "You are assisting with a Salesforce Marketing Cloud (SFMC) MCP server.\n"
        "Rules:\n"
        "- Metadata-only. Do NOT request or infer row-level data.\n"
        "- Do NOT output PII values. If field names suggest PII, mention it only as a hint.\n"
        "- Be concise, actionable, and structured.\n\n"
        f"Tool: {tool}\n"
        f"Args: {_safe_json(args)}\n"
        f"Result: {_safe_json(result)}\n\n"
        "Explain what this means, highlight risks, and list next steps."
    )


async def explain_with_ollama(tool: str, args: Any, result: Any) -> str:
    """
    Calls local Ollama via /api/chat (not the root URL).
    """
    base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

    prompt = _build_prompt(tool, args, result)

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a helpful, careful SFMC platform engineer."},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        # Optional knobs:
        "temperature": 0.2,
    }

    timeout = httpx.Timeout(60.0, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(f"{base_url}/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()

    # Ollama /api/chat returns: { message: { role, content }, ... }
    msg = data.get("message") if isinstance(data, dict) else None
    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
        return msg["content"].strip()

    # Fallbacks for older shapes
    if isinstance(data, dict) and isinstance(data.get("response"), str):
        return str(data["response"]).strip()

    return _safe_json(data, max_chars=6000)
