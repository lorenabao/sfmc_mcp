from mcp.server.fastmcp import FastMCP

from ..sfmc import SfmcClient
from ..guardrails import clamp_limit
from .common import ok, fail, ToolError


def _safe_journey_summary(j: dict) -> dict:
    return {
        "id": j.get("id"),
        "key": j.get("key"),
        "name": j.get("name"),
        "status": j.get("status"),
        "version": j.get("version"),
        "createdDate": j.get("createdDate"),
        "modifiedDate": j.get("modifiedDate"),
        "description": j.get("description"),
        "categoryId": j.get("categoryId"),
        "definitionId": j.get("definitionId"),
    }


def extract_entry_de_reference(journey_payload: dict) -> dict | None:
    if not isinstance(journey_payload, dict):
        return None

    candidates: list[dict] = []

    entry_source = journey_payload.get("entrySource")
    if isinstance(entry_source, dict):
        candidates.append(entry_source)

    triggers = journey_payload.get("triggers")
    if isinstance(triggers, list):
        candidates.extend(t for t in triggers if isinstance(t, dict))

    definition = journey_payload.get("definition")
    if isinstance(definition, dict):
        def_triggers = definition.get("triggers")
        if isinstance(def_triggers, list):
            candidates.extend(t for t in def_triggers if isinstance(t, dict))

    for c in candidates:
        customer_key = c.get("dataExtensionKey") or c.get("customerKey") or c.get("eventDefinitionKey")
        object_id = c.get("dataExtensionId") or c.get("objectId")
        if customer_key:
            return {"customer_key": customer_key, "object_id": object_id}

    return None


async def resolve_de_metadata(sfmc: SfmcClient, customer_key: str) -> dict | None:
    xml = await sfmc.soap_retrieve(
        object_type="DataExtension",
        props=["CustomerKey", "Name", "ObjectID"],
        filter_xml=f"""
<SimpleFilterPart>
  <Property>CustomerKey</Property>
  <SimpleOperator>equals</SimpleOperator>
  <Value>{customer_key}</Value>
</SimpleFilterPart>
""".strip(),
    )
    items = parse_data_extensions_from_retrieve(xml["xml"], limit=1)
    return items[0] if items else None


def register_journey_tools(mcp: FastMCP, sfmc: SfmcClient) -> None:
    @mcp.tool()
    async def list_journeys(limit: int = 20, status: str | None = None, query: str | None = None) -> dict:
        tool = "list_journeys"
        limit_eff = clamp_limit(limit)

        try:
            data = await sfmc.rest_get("/interaction/v1/interactions", params={"pageSize": min(limit_eff, 50), "page": 1})
        except Exception as e:
            return fail(tool, ToolError("SFMC_REST_ERROR", "REST request failed", {"error": str(e)}))

        items = data.get("items") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if not isinstance(items, list):
            items = []

        if status:
            items = [j for j in items if str(j.get("status", "")).lower() == status.lower()]

        if query:
            q = query.lower().strip()
            items = [j for j in items if q in str(j.get("name", "")).lower() or q in str(j.get("key", "")).lower()]

        safe_items = [_safe_journey_summary(j) for j in items[:limit_eff]]

        return ok(
            tool,
            {"count": len(safe_items), "items": safe_items},
            meta={"limits": {"requested": limit, "effective": limit_eff}},
            warnings=["Metadata-only. No contact or entry history is accessed."],
        )

    @mcp.tool()
    async def describe_journey(journey_id: str) -> dict:
        tool = "describe_journey"
        try:
            data = await sfmc.rest_get(f"/interaction/v1/interactions/{journey_id}")
        except Exception as e:
            return fail(tool, ToolError("SFMC_REST_ERROR", "REST request failed", {"error": str(e)}))

        journey = _safe_journey_summary(data if isinstance(data, dict) else {})

        activities = (data.get("activities") if isinstance(data, dict) else None) or (
            data.get("steps") if isinstance(data, dict) else None
        )
        activity_count = len(activities) if isinstance(activities, list) else None

        entry_ref = extract_entry_de_reference(data if isinstance(data, dict) else {})
        entry_de = None

        if entry_ref and entry_ref.get("customer_key"):
            entry_de = await resolve_de_metadata(sfmc, str(entry_ref["customer_key"]))

        return ok(
            tool,
            {
                "journey": journey,
                "entry_source": {
                    "type": "DataExtension" if entry_de else None,
                    "customer_key": entry_ref.get("customer_key") if entry_ref else None,
                    "object_id": entry_ref.get("object_id") if entry_ref else None,
                    "name": entry_de.get("Name") if entry_de else None,
                },
                "safe_hints": {"activity_count": activity_count},
            },
            warnings=[
                "Entry source resolution is best-effort (Journey Builder payloads are not stable).",
                "Metadata-only. No row-level data or contact data accessed.",
            ],
        )
