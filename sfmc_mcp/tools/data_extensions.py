from mcp.server.fastmcp import FastMCP

from ..sfmc import (
    SfmcClient,
    parse_overall_status,
    parse_data_extensions_from_retrieve,
    parse_de_fields,
    parse_fault,
)

from ..guardrails import clamp_limit, PII_FIELD_HINTS
from .common import ok, fail, ToolError


def register_data_extension_tools(mcp: FastMCP, sfmc: SfmcClient) -> None:
    @mcp.tool()
    async def list_data_extensions(limit: int = 20) -> dict:
        """
        List Data Extensions (safe metadata only).
        """
        tool = "list_data_extensions"
        limit_eff = clamp_limit(limit)

        xml = await sfmc.soap_retrieve(
            object_type="DataExtension",
            props=["CustomerKey", "Name", "ObjectID"],
        )

        overall = parse_overall_status(xml["xml"])
        fault = parse_fault(xml["xml"])
        items = parse_data_extensions_from_retrieve(xml["xml"], limit=limit_eff)

        if fault:
            return fail(tool, ToolError("SFMC_SOAP_FAULT", "SOAP fault received from SFMC", fault))

        return ok(
            tool,
            {
                "overall_status": overall,
                "count": len(items),
                "items": items,
            },
            meta={"limits": {"requested": limit, "effective": limit_eff}},
        )

    @mcp.tool()
    async def describe_data_extension(customer_key: str, limit: int = 200) -> dict:
        """
        Describe a Data Extension fields (metadata-only).
        Returns schema; no rows; no values.
        """
        tool = "describe_data_extension"
        limit_eff = clamp_limit(limit)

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
        fields = parse_de_fields(xml["xml"], limit=limit_eff)

        if fault:
            return fail(tool, ToolError("SFMC_SOAP_FAULT", "SOAP fault received from SFMC", fault))

        pii_hints = [
            f["Name"]
            for f in fields
            if f.get("Name") and PII_FIELD_HINTS.search(str(f["Name"]))
        ][:20]

        return ok(
            tool,
            {
                "customer_key": customer_key,
                "overall_status": overall,
                "count": len(fields),
                "pii_field_name_hints": pii_hints,
                "fields": fields,
            },
            meta={"limits": {"requested": limit, "effective": limit_eff}},
        )

    @mcp.tool()
    async def analyze_entry_de_readiness(entry_de_customer_key: str) -> dict:
        """
        Enterprise-safe analysis of an Entry Data Extension (metadata only).
        No row-level queries. No PII values.
        """
        tool = "analyze_entry_de_readiness"

        de_xml = await sfmc.soap_retrieve(
            object_type="DataExtension",
            props=["CustomerKey", "Name", "ObjectID"],
            filter_xml=f"""
<SimpleFilterPart>
  <Property>CustomerKey</Property>
  <SimpleOperator>equals</SimpleOperator>
  <Value>{entry_de_customer_key}</Value>
</SimpleFilterPart>
""".strip(),
        )

        de_overall = parse_overall_status(de_xml["xml"])
        de_fault = parse_fault(de_xml["xml"])
        de_items = parse_data_extensions_from_retrieve(de_xml["xml"], limit=1)

        if de_fault:
            return fail(tool, ToolError("SFMC_SOAP_FAULT", "SOAP fault received from SFMC", de_fault))

        de_found = len(de_items) == 1
        de_name = de_items[0]["Name"] if de_found else None
        de_object_id = de_items[0]["ObjectID"] if de_found else None

        if not de_found:
            return ok(
                tool,
                {
                    "entry_de_customer_key": entry_de_customer_key,
                    "de_found": False,
                    "checks": [{"check": "de_exists", "ok": False, "detail": "No DE returned for this CustomerKey."}],
                    "next_steps": [
                        "Verify the CustomerKey is correct and exists in this BU.",
                        "If using multiple BUs, ensure SFMC_ACCOUNT_ID is set to the correct MID.",
                    ],
                },
            )

        fields_xml = await sfmc.soap_retrieve(
            object_type="DataExtensionField",
            props=["Name", "FieldType", "MaxLength", "IsPrimaryKey", "IsRequired", "Ordinal"],
            filter_xml=f"""
<SimpleFilterPart>
  <Property>DataExtension.CustomerKey</Property>
  <SimpleOperator>equals</SimpleOperator>
  <Value>{entry_de_customer_key}</Value>
</SimpleFilterPart>
""".strip(),
        )

        fields_overall = parse_overall_status(fields_xml["xml"])
        fields_fault = parse_fault(fields_xml["xml"])
        fields = parse_de_fields(fields_xml["xml"], limit=500)

        if fields_fault:
            return fail(tool, ToolError("SFMC_SOAP_FAULT", "SOAP fault received from SFMC", fields_fault))

        pii_hints = [
            f["Name"]
            for f in fields
            if f.get("Name") and PII_FIELD_HINTS.search(str(f["Name"]))
        ][:20]

        pk_fields = [f for f in fields if (str(f.get("IsPrimaryKey") or "")).lower() == "true"]
        pk_ok = len(pk_fields) >= 1
        pk_names = [f.get("Name") for f in pk_fields if f.get("Name")]

        pk_required_ok = (
            any((str(f.get("IsRequired") or "")).lower() == "true" for f in pk_fields)
            if pk_ok
            else False
        )

        checks = [
            {"check": "de_exists", "ok": True, "detail": f"{de_name} ({de_object_id})"},
            {"check": "fields_retrieve_ok", "ok": bool(fields_overall and "OK" in (fields_overall or "")), "detail": fields_overall},
            {"check": "has_fields", "ok": len(fields) > 0, "detail": f"{len(fields)} fields"},
            {"check": "has_primary_key", "ok": pk_ok, "detail": f"PK fields: {pk_names}"},
            {"check": "primary_key_required", "ok": pk_required_ok if pk_ok else False, "detail": "PK marked Required" if pk_required_ok else "PK not Required"},
        ]

        next_steps = [
            "Confirm this DE is configured as the Journey Entry Source (UI).",
            "Check Journey Entry Settings (re-entry, schedule).",
            "Check Journey filters / decision splits excluding contacts.",
            "Check the automation/query populating this Entry DE ran recently (UI/logs).",
        ]
        if pii_hints:
            next_steps.insert(0, "PII hints detected in field names—keep all tooling metadata-only (no value queries).")
        if not pk_ok:
            next_steps.insert(0, "Fix: Entry DE should have a Primary Key (SubscriberKey/ContactKey/CustomerId).")
        if pk_ok and not pk_required_ok:
            next_steps.insert(0, "Review: PK exists but is not Required—can cause inconsistent entry behavior.")

        return ok(
            tool,
            {
                "entry_de_customer_key": entry_de_customer_key,
                "de_found": True,
                "de_name": de_name,
                "de_object_id": de_object_id,
                "overall_status": {"data_extension": de_overall, "fields": fields_overall},
                "pii_field_name_hints": pii_hints,
                "primary_key_fields": pk_names,
                "checks": checks,
                "next_steps": next_steps,
            },
        )
