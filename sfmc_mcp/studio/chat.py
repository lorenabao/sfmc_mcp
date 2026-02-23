from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx


# ------------------------------------------------------------
# Utilities
# ------------------------------------------------------------

def _tool_to_dict(t: Any) -> dict:
    if isinstance(t, dict):
        return t
    md = getattr(t, "model_dump", None)
    if callable(md):
        try:
            out = md()
            if isinstance(out, dict):
                return out
        except Exception:
            pass
    out: dict[str, Any] = {}
    for key in ("name", "title", "description", "inputSchema", "outputSchema", "annotations"):
        if hasattr(t, key):
            out[key] = getattr(t, key)
    return out


def _safe_json(obj: Any, max_chars: int = 12000) -> str:
    try:
        s = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    except Exception:
        s = str(obj)
    if len(s) > max_chars:
        return s[:max_chars] + "\n... [truncated]"
    return s


def _parse_json_strict(s: str) -> dict[str, Any] | None:
    s = (s or "").strip()
    if s.startswith("```"):
        s = s.strip().strip("`")
        s = s.replace("json\n", "", 1).strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _allowlisted_tools(tools: list[dict]) -> set[str]:
    allowed = {
        "ping_sfmc",
        "list_data_extensions",
        "describe_data_extension",
        "analyze_entry_de_readiness",
        "list_journeys",
        "describe_journey",
        "analyze_journey_readiness",
        # future:
        # "count_data_extensions",
        # "count_journeys",
    }
    available = {t.get("name") for t in tools if t.get("name")}
    return {t for t in allowed if t in available}


def _tool_catalog(tools: list[dict], allow: set[str]) -> str:
    lines = []
    for t in tools:
        name = t.get("name")
        if name not in allow:
            continue
        desc = (t.get("description") or "").strip().replace("\n", " ")
        schema = t.get("inputSchema") or {}
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}

        arg_bits = []
        for arg_name, prop in props.items():
            default = prop.get("default") if isinstance(prop, dict) else None
            req = arg_name in required
            if default is not None:
                arg_bits.append(f"{arg_name}{'*' if req else ''}={default!r}")
            else:
                arg_bits.append(f"{arg_name}{'*' if req else ''}")

        args_str = ", ".join(arg_bits) if arg_bits else "(no args)"
        lines.append(f"- {name}: {desc} | args: {args_str}")
    return "\n".join(lines)


# ------------------------------------------------------------
# Ollama
# ------------------------------------------------------------

async def _ollama_chat(messages: list[dict], *, temperature: float = 0.2) -> str:
    base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

    payload = {"model": model, "messages": messages, "stream": False, "temperature": temperature}
    timeout = httpx.Timeout(60.0, connect=5.0)

    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(f"{base_url}/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()

    msg = data.get("message") if isinstance(data, dict) else None
    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
        return msg["content"].strip()

    if isinstance(data, dict) and isinstance(data.get("response"), str):
        return str(data["response"]).strip()

    return _safe_json(data, max_chars=6000)


# ------------------------------------------------------------
# MCP unwrapping (dict, list[dict], list[str] repr)
# ------------------------------------------------------------

def _extract_text_field_from_repr(s: str) -> str | None:
    """
    Robustly extract the value of text='...' or text="..." from a repr-like string, e.g.

      "type='text' text='{\\n  \"ok\": true ... }' annotations=None _meta=None"

    This is a scanner (not regex), supports escapes.
    """
    if not isinstance(s, str):
        return None

    key = "text="
    idx = s.find(key)
    if idx == -1:
        return None

    i = idx + len(key)
    if i >= len(s):
        return None

    quote = s[i]
    if quote not in ("'", '"'):
        return None

    i += 1
    out_chars: list[str] = []
    escaped = False

    while i < len(s):
        ch = s[i]
        if escaped:
            out_chars.append(ch)
            escaped = False
        else:
            if ch == "\\":
                escaped = True
            elif ch == quote:
                # end of quoted string
                return "".join(out_chars)
            else:
                out_chars.append(ch)
        i += 1

    return None


def _maybe_json_loads_from_text(txt: str) -> Any:
    if not isinstance(txt, str):
        return txt

    candidate = txt.strip()

    # 1) direct JSON
    try:
        return json.loads(candidate)
    except Exception:
        pass

    # 2) unescape (\n, \", etc.) then JSON
    try:
        unescaped = bytes(candidate, "utf-8").decode("unicode_escape")
        return json.loads(unescaped)
    except Exception:
        pass

    # 3) sometimes repr contains doubled backslashes, try a softer replace
    try:
        softened = candidate.replace("\\\\n", "\\n").replace("\\\\t", "\\t").replace("\\\\r", "\\r").replace('\\\\\"', '\\"')
        unescaped2 = bytes(softened, "utf-8").decode("unicode_escape")
        return json.loads(unescaped2)
    except Exception:
        pass

    return txt


def _unwrap_mcp_content(tool_result: Any) -> Any:
    """
    Supports:
    A) {"content":[{"type":"text","text":"{...json...}"}], ...}
    B) [{"type":"text","text":"{...json...}"}]
    C) ["type='text' text='{\\n ... }' annotations=None _meta=None"]  <-- your case
    D) {"content":[{"type":"json","json":{...}}], ...}
    """
    # Case C: list[str] repr()
    if isinstance(tool_result, list) and tool_result and isinstance(tool_result[0], str):
        raw = tool_result[0]
        inner = _extract_text_field_from_repr(raw)
        if inner is None:
            return tool_result
        return _maybe_json_loads_from_text(inner)

    # Case B: list[dict]
    if isinstance(tool_result, list) and tool_result:
        first = tool_result[0]
        if isinstance(first, dict):
            ctype = first.get("type")
            if ctype == "json" and "json" in first:
                return first.get("json")
            if ctype == "text" and isinstance(first.get("text"), str):
                return _maybe_json_loads_from_text(first["text"])
        return tool_result

    # Case A/D: dict with content[]
    if isinstance(tool_result, dict):
        content = tool_result.get("content")
        if isinstance(content, list) and content:
            first = content[0]
            if isinstance(first, dict):
                ctype = first.get("type")
                if ctype == "json" and "json" in first:
                    return first.get("json")
                if ctype == "text" and isinstance(first.get("text"), str):
                    return _maybe_json_loads_from_text(first["text"])
        return tool_result

    return tool_result


def _find_first_list(obj: Any) -> list[dict]:
    """
    Find list-of-dicts under common keys, including nested data.items (your tool payload).
    """
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]

    if not isinstance(obj, dict):
        return []

    for key in ("items", "results", "journeys", "data_extensions", "dataExtensions"):
        v = obj.get(key)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]

    data = obj.get("data")
    if isinstance(data, dict):
        for key in ("items", "results", "journeys", "data_extensions", "dataExtensions"):
            v = data.get(key)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]

    return []


# ------------------------------------------------------------
# Deterministic formatters (NO LLM for list tools)
# ------------------------------------------------------------

def _fmt_de_row(d: dict) -> str:
    name = d.get("Name") or d.get("name") or "(no name)"
    ck = d.get("CustomerKey") or d.get("customerKey") or d.get("customer_key") or d.get("key")
    oid = d.get("ObjectID") or d.get("objectId") or d.get("ObjectId")

    bits = [f"**{name}**"]
    meta = []
    if ck:
        meta.append(f"key: `{ck}`")
    if oid:
        meta.append(f"objectId: `{oid}`")
    if meta:
        bits.append(" — " + ", ".join(meta))
    return "".join(bits)


def _format_list_data_extensions(tool_result: Any, *, limit_requested: int | None = None) -> str:
    unwrapped = _unwrap_mcp_content(tool_result)
    des = _find_first_list(unwrapped)

    if not des:
        diag = _safe_json(unwrapped, max_chars=1600)
        return (
            "I ran `list_data_extensions` but could not find a Data Extensions list in the tool result.\n\n"
            "This indicates the result is still in an unexpected shape.\n\n"
            "Debug preview (truncated):\n"
            f"```json\n{diag}\n```"
        )

    if isinstance(limit_requested, int):
        des = des[: max(1, limit_requested)]

    lines = ["Here are the Data Extensions returned by `list_data_extensions`:\n"]
    for idx, d in enumerate(des, start=1):
        lines.append(f"{idx}. {_fmt_de_row(d)}")
    return "\n".join(lines)


def _fmt_journey_row(j: dict) -> str:
    name = j.get("name") or j.get("Name") or "(no name)"
    jid = j.get("id") or j.get("Id") or j.get("journeyId") or j.get("journey_id")
    status = j.get("status") or j.get("Status")
    version = j.get("version") or j.get("Version")

    bits = [f"**{name}**"]
    meta = []
    if jid:
        meta.append(f"id: `{jid}`")
    if status:
        meta.append(f"status: `{status}`")
    if version is not None:
        meta.append(f"version: `{version}`")
    if meta:
        bits.append(" — " + ", ".join(meta))
    return "".join(bits)


def _format_list_journeys(tool_result: Any, *, limit_requested: int | None = None) -> str:
    unwrapped = _unwrap_mcp_content(tool_result)
    journeys = _find_first_list(unwrapped)

    if not journeys:
        diag = _safe_json(unwrapped, max_chars=1600)
        return (
            "I ran `list_journeys` but could not find a journeys list in the tool result.\n\n"
            "Debug preview (truncated):\n"
            f"```json\n{diag}\n```"
        )

    if isinstance(limit_requested, int):
        journeys = journeys[: max(1, limit_requested)]

    lines = ["Here are the journeys returned by `list_journeys`:\n"]
    for idx, j in enumerate(journeys, start=1):
        lines.append(f"{idx}. {_fmt_journey_row(j)}")
    return "\n".join(lines)


# ------------------------------------------------------------
# Heuristic planner
# ------------------------------------------------------------

_RE_NUM = re.compile(r"\b(\d{1,4})\b")


def _heuristic_plan(question: str, allow: set[str]) -> dict[str, Any] | None:
    q = (question or "").strip().lower()

    wants_list = any(x in q for x in ["list ", "lista", "dame ", "muéstrame", "muestrame"])
    wants_count = any(x in q for x in ["how many", "cuánt", "cuantas", "cuánto", "cuanto", "total", "número", "numero"])

    mentions_journeys = "journey" in q or "journeys" in q
    mentions_des = ("data extension" in q) or ("data extensions" in q) or (re.search(r"\bdes\b", q) is not None)

    if wants_list and mentions_journeys and "list_journeys" in allow:
        n = 20
        m = _RE_NUM.search(q)
        if m:
            try:
                n = int(m.group(1))
            except Exception:
                n = 20
        return {"tool": "list_journeys", "args": {"limit": max(1, min(n, 200))}}

    if wants_count and mentions_journeys and "list_journeys" in allow:
        return {"tool": "list_journeys", "args": {"limit": 200}}

    if wants_list and mentions_des and "list_data_extensions" in allow:
        n = 20
        m = _RE_NUM.search(q)
        if m:
            try:
                n = int(m.group(1))
            except Exception:
                n = 20
        return {"tool": "list_data_extensions", "args": {"limit": max(1, min(n, 200))}}

    if wants_count and mentions_des and "list_data_extensions" in allow:
        return {"tool": "list_data_extensions", "args": {"limit": 200}}

    return None


# ------------------------------------------------------------
# Public function used by app.py
# ------------------------------------------------------------

async def answer_with_tools(question: str, tools_raw: list[Any], *, tool_runner) -> dict:
    tools = [_tool_to_dict(t) for t in (tools_raw or [])]
    allow = _allowlisted_tools(tools)

    plan = _heuristic_plan(question, allow)

    if plan is None:
        catalog = _tool_catalog(tools, allow)
        system = (
            "You are a careful SFMC platform engineer inside an enterprise-safe tool UI.\n"
            "CRITICAL RULES:\n"
            "- Metadata-only. Never request or infer row-level data.\n"
            "- Never output PII values.\n"
            "- Prefer the minimum number of tool calls.\n"
            "- If a total cannot be computed with available tools, use tools to gather what is available, then explain limitations.\n\n"
            "Choose at most ONE tool call or answer directly.\n"
            "When selecting a tool, respond ONLY with strict JSON:\n"
            '  {"action":"tool","tool":"TOOL_NAME","args":{...}}\n'
            'or {"action":"final","answer":"..."}\n\n'
            f"Tool catalog:\n{catalog}\n"
        )

        raw_choice = await _ollama_chat(
            [{"role": "system", "content": system}, {"role": "user", "content": question}],
            temperature=0.1,
        )
        choice = _parse_json_strict(raw_choice)

        if choice and choice.get("action") == "tool":
            tool_name = str(choice.get("tool", "")).strip()
            args = choice.get("args") if isinstance(choice.get("args"), dict) else {}
            if tool_name in allow:
                plan = {"tool": tool_name, "args": args}

        if plan is None and choice and choice.get("action") == "final":
            return {"answer": str(choice.get("answer", "")).strip(), "used_tools": [], "tool_results": []}

        if plan is None:
            direct = await _ollama_chat(
                [{"role": "system", "content": system},
                 {"role": "user", "content": f"Answer directly. Question: {question}"}],
                temperature=0.2,
            )
            return {"answer": direct, "used_tools": [], "tool_results": []}

    tool_name = plan["tool"]
    args = plan.get("args") or {}
    tool_result = await tool_runner(tool_name, args)

    if tool_name == "list_data_extensions":
        limit_req = args.get("limit") if isinstance(args, dict) else None
        answer = _format_list_data_extensions(tool_result, limit_requested=limit_req)

        ql = (question or "").lower()
        if any(x in ql for x in ["how many", "cuánt", "cuantas", "total", "número", "numero"]):
            unwrapped = _unwrap_mcp_content(tool_result)
            returned = None
            if isinstance(unwrapped, dict):
                data = unwrapped.get("data")
                if isinstance(data, dict) and isinstance(data.get("count"), int):
                    returned = data["count"]
            if isinstance(returned, int):
                answer = (
                    f"I can see **{returned}** Data Extensions in this response (limited by the tool).\n\n"
                    + answer
                    + "\n\nNote: This is not an exact total count. For an exact total, we’d add `count_data_extensions` using SOAP ContinueRequest (metadata-only)."
                )
            else:
                answer += (
                    "\n\nNote: This is not an exact total count. For an exact total, we’d add `count_data_extensions` using SOAP ContinueRequest (metadata-only)."
                )

        return {"answer": answer, "used_tools": [{"tool": tool_name, "args": args}], "tool_results": [tool_result]}

    if tool_name == "list_journeys":
        limit_req = args.get("limit") if isinstance(args, dict) else None
        answer = _format_list_journeys(tool_result, limit_requested=limit_req)
        ql = (question or "").lower()
        if any(x in ql for x in ["how many", "cuánt", "cuantas", "total", "número", "numero"]):
            answer += (
                "\n\nNote: This is not an exact total count. To provide an exact number, we’d add `count_journeys` with pagination (metadata-only)."
            )
        return {"answer": answer, "used_tools": [{"tool": tool_name, "args": args}], "tool_results": [tool_result]}

    # For analysis tools, allow LLM but forbid inventions
    catalog = _tool_catalog(tools, allow)
    system_final = (
        "You are a careful SFMC platform engineer.\n"
        "CRITICAL:\n"
        "- Use ONLY the tool result provided below.\n"
        "- Do NOT invent IDs, names, statuses, counts, or keys.\n"
        "- If a field is missing, say it is not available.\n"
        "- No PII values. Metadata-only.\n\n"
        f"Available tools:\n{catalog}\n"
    )

    final_messages = [
        {"role": "system", "content": system_final},
        {"role": "user", "content": question},
        {"role": "assistant", "content": f"TOOL_USED: {tool_name}\nARGS:\n{_safe_json(args)}\nRESULT:\n{_safe_json(tool_result)}"},
        {"role": "user", "content": "Answer clearly. If something is unknown, explicitly say so."},
    ]

    final_text = await _ollama_chat(final_messages, temperature=0.2)

    return {"answer": final_text, "used_tools": [{"tool": tool_name, "args": args}], "tool_results": [tool_result]}
