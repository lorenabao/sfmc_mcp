from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from ..guardrails import PII_FIELD_HINTS, clamp_limit
from ..sfmc import (
    SfmcClient,
    parse_data_extensions_from_retrieve,
    parse_de_fields,
    parse_fault,
    parse_overall_status,
)
from .common import ToolError, fail, ok


# ------------------------------------------------------------
# Internal helpers (metadata-only, defensive)
# ------------------------------------------------------------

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


def _extract_entry_de_reference(journey_payload: dict) -> dict | None:
    """
    Best-effort extraction of Entry DE reference from a Journey payload.
    SFMC Journey payloads are not guaranteed stable.
    """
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
            return {"customer_key": str(customer_key), "object_id": object_id}

    return None


async def _resolve_de_metadata(sfmc: SfmcClient, customer_key: str) -> dict | None:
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


async def _describe_de_fields(sfmc: SfmcClient, customer_key: str, limit: int = 500) -> dict:
    """
    Returns: { overall_status, fault, fields, pii_hints, pk_names, pk_required_ok }
    """
    xml = await sfmc.soap_retrieve(
        object_type="DataExtensionField",
        props=["Name", "FieldType", "MaxLength", "IsPrimaryKey", "IsRequired", "Ordinal"],
        filter_xml=f"""
<SimpleFilterPart>
  <Property>DataExtension.CustomerKey</Property>
  <SimpleOperator>equals</SimpleOperator>
  <Value>{customer_key}</Value>
</SimpleFilterPart>
""".strip(),
    )

    overall = parse_overall_status(xml["xml"])
    fault = parse_fault(xml["xml"])
    fields = parse_de_fields(xml["xml"], limit=limit)

    pii_hints = [
        f["Name"]
        for f in fields
        if f.get("Name") and PII_FIELD_HINTS.search(str(f["Name"]))
    ][:20]

    pk_fields = [f for f in fields if (str(f.get("IsPrimaryKey") or "")).lower() == "true"]
    pk_names = [f.get("Name") for f in pk_fields if f.get("Name")]
    pk_required_ok = (
        any((str(f.get("IsRequired") or "")).lower() == "true" for f in pk_fields)
        if pk_fields
        else False
    )

    return {
        "overall_status": overall,
        "fault": fault,
        "fields": fields,
        "pii_field_name_hints": pii_hints,
        "primary_key_fields": pk_names,
        "primary_key_required_ok": pk_required_ok,
    }


def _mk_check(check: str, ok_: bool, severity: str, detail: str) -> dict:
    return {"check": check, "ok": ok_, "severity": severity, "detail": detail}


# ------------------------------------------------------------
# Tool registration
# ------------------------------------------------------------

def register_journey_readiness_tools(mcp: FastMCP, sfmc: SfmcClient) -> None:
    @mcp.tool()
    async def analyze_journey_readiness(journey_id: str, field_limit: int = 500) -> dict:
        """
        Cross-check Journey + Entry DE readiness (metadata-only).
        - Retrieves Journey metadata via REST
        - Best-effort resolves Entry DE CustomerKey
        - Validates Entry DE exists + schema health checks (PK, required, PII name hints)
        Never queries row-level data. Never returns PII values.
        """
        tool = "analyze_journey_readiness"
        field_limit_eff = clamp_limit(field_limit)
        warnings: list[str] = [
            "Metadata-only. No row-level data or contact data is accessed.",
            "Entry DE resolution is best-effort; Journey payloads are not stable.",
        ]

        # 1) Journey fetch
        try:
            payload = await sfmc.rest_get(f"/interaction/v1/interactions/{journey_id}")
        except Exception as e:
            return fail(tool, ToolError("SFMC_REST_ERROR", "REST request failed", {"error": str(e)}))

        journey = _safe_journey_summary(payload if isinstance(payload, dict) else {})

        # 2) Entry DE ref extraction
        entry_ref = _extract_entry_de_reference(payload if isinstance(payload, dict) else {})
        if not entry_ref or not entry_ref.get("customer_key"):
            checks = [
                _mk_check(
                    "entry_de_reference_found",
                    False,
                    "high",
                    "Could not locate an Entry DE reference in this Journey payload.",
                )
            ]
            next_steps = [
                "Open Journey Builder and confirm the Entry Source type (Data Extension vs Event).",
                "If Entry Source is not a DE, this tool cannot validate schema readiness.",
                "If it is a DE, Journey payload may differ by version/BU; consider adding additional extraction paths.",
            ]
            return ok(
                tool,
                {
                    "journey": journey,
                    "entry_source": None,
                    "checks": checks,
                    "next_steps": next_steps,
                },
                meta={"limits": {"field_limit_requested": field_limit, "field_limit_effective": field_limit_eff}},
                warnings=warnings,
            )

        entry_customer_key = str(entry_ref["customer_key"])

        # 3) Resolve Entry DE metadata
        try:
            entry_de = await _resolve_de_metadata(sfmc, entry_customer_key)
        except Exception as e:
            return fail(tool, ToolError("SFMC_SOAP_ERROR", "SOAP request failed while resolving DE metadata", {"error": str(e)}))

        if not entry_de:
            checks = [
                _mk_check("entry_de_reference_found", True, "info", f"Entry DE CustomerKey found: {entry_customer_key}"),
                _mk_check("entry_de_exists_in_bu", False, "high", "No DataExtension returned for this CustomerKey in current BU."),
            ]
            next_steps = [
                "Verify you're scoped to the correct MID (SFMC_ACCOUNT_ID) if multiple BUs.",
                "Verify the Journey Entry DE lives in this BU and is accessible to this Installed Package.",
                "Confirm the CustomerKey in Journey config matches the DE CustomerKey (not Name).",
            ]
            return ok(
                tool,
                {
                    "journey": journey,
                    "entry_source": {
                        "type": "DataExtension",
                        "customer_key": entry_customer_key,
                        "object_id": entry_ref.get("object_id"),
                        "name": None,
                    },
                    "checks": checks,
                    "next_steps": next_steps,
                },
                meta={"limits": {"field_limit_requested": field_limit, "field_limit_effective": field_limit_eff}},
                warnings=warnings,
            )

        # 4) Describe Entry DE schema
        schema = await _describe_de_fields(sfmc, entry_customer_key, limit=field_limit_eff)
        if schema.get("fault"):
            return fail(tool, ToolError("SFMC_SOAP_FAULT", "SOAP fault received while retrieving DE fields", schema["fault"]))

        fields = schema["fields"]
        pk_names = schema["primary_key_fields"]
        pk_required_ok = schema["primary_key_required_ok"]
        pii_hints = schema["pii_field_name_hints"]

        # 5) Checks
        checks: list[dict] = []
        checks.append(_mk_check("entry_de_reference_found", True, "info", f"Entry DE CustomerKey found: {entry_customer_key}"))
        checks.append(_mk_check("entry_de_exists_in_bu", True, "info", f"DE found: {entry_de.get('Name')} ({entry_de.get('ObjectID')})"))
        checks.append(_mk_check("entry_de_has_fields", len(fields) > 0, "high", f"{len(fields)} fields returned"))

        has_pk = len(pk_names) > 0
        checks.append(_mk_check("entry_de_has_primary_key", has_pk, "high", f"PK fields: {pk_names}" if has_pk else "No Primary Key fields found"))

        if has_pk:
            checks.append(
                _mk_check(
                    "entry_de_primary_key_required",
                    bool(pk_required_ok),
                    "medium",
                    "At least one PK is marked Required" if pk_required_ok else "PK exists but none marked Required",
                )
            )

        if pii_hints:
            checks.append(
                _mk_check(
                    "pii_field_name_hints_present",
                    True,
                    "info",
                    f"PII-like field names detected (hints): {pii_hints}",
                )
            )

        # 6) Findings / next steps
        next_steps: list[str] = [
            "Confirm Journey Entry Settings: re-entry rules, schedule, and source configuration in Journey Builder.",
            "Validate that the automation/query populating the Entry DE runs successfully (UI/logs).",
            "Review Journey filters / decision splits that might exclude intended audience.",
        ]
        if not has_pk:
            next_steps.insert(0, "Fix: Entry DE should have a Primary Key (SubscriberKey/ContactKey/CustomerId).")
        if has_pk and not pk_required_ok:
            next_steps.insert(0, "Review: PK exists but isn't Required—can cause inconsistent entry behavior.")
        if pii_hints:
            next_steps.insert(0, "PII hints in schema names—keep tooling metadata-only; never query values for those fields.")

        # Overall readiness heuristic (metadata-only)
        readiness = {
            "ready": bool(len(fields) > 0 and has_pk),
            "risk_level": "high" if (len(fields) == 0 or not has_pk) else ("medium" if (has_pk and not pk_required_ok) else "low"),
        }

        return ok(
            tool,
            {
                "journey": journey,
                "entry_source": {
                    "type": "DataExtension",
                    "customer_key": entry_customer_key,
                    "object_id": entry_ref.get("object_id"),
                    "name": entry_de.get("Name"),
                },
                "readiness": readiness,
                "schema_summary": {
                    "field_count": len(fields),
                    "primary_key_fields": pk_names,
                    "primary_key_required_ok": pk_required_ok,
                    "pii_field_name_hints": pii_hints,
                    "soap_overall_status": schema.get("overall_status"),
                },
                "checks": checks,
                "next_steps": next_steps,
            },
            meta={"limits": {"field_limit_requested": field_limit, "field_limit_effective": field_limit_eff}},
            warnings=warnings,
        )
