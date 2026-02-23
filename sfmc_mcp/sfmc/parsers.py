from __future__ import annotations

import xml.etree.ElementTree as ET


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_overall_status(xml_text: str) -> str | None:
    root = ET.fromstring(xml_text)
    for el in root.iter():
        if _local(el.tag) == "OverallStatus":
            return (el.text or "").strip()
    return None


def parse_fault(xml_text: str) -> dict | None:
    """
    Best-effort SOAP fault parsing (safe, metadata-only).
    """
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return {"faultcode": "ParseError", "faultstring": "Cannot parse SOAP XML."}

    fault = None
    for el in root.iter():
        if _local(el.tag) == "Fault":
            fault = el
            break
    if fault is None:
        return None

    out: dict[str, str] = {}
    for child in fault.iter():
        name = _local(child.tag)
        if name in ("faultcode", "faultstring"):
            out[name] = (child.text or "").strip()
    return out or {"faultstring": "Unknown SOAP fault"}


def parse_data_extensions_from_retrieve(xml_text: str, limit: int = 20) -> list[dict]:
    """
    Extract DataExtension results from RetrieveResponseMsg.
    """
    root = ET.fromstring(xml_text)
    items: list[dict] = []

    for res in root.iter():
        if _local(res.tag) != "Results":
            continue

        # Only pick DataExtension-shaped results
        obj = {}
        for ch in list(res):
            k = _local(ch.tag)
            if k in ("CustomerKey", "Name", "ObjectID"):
                obj[k] = (ch.text or "").strip() if ch.text else None

        if obj:
            items.append(obj)
        if len(items) >= limit:
            break

    return items


def parse_de_fields(xml_text: str, limit: int = 200) -> list[dict]:
    """
    Extract DataExtensionField results (schema only).
    """
    root = ET.fromstring(xml_text)
    fields: list[dict] = []

    for res in root.iter():
        if _local(res.tag) != "Results":
            continue

        f: dict[str, str | None] = {}
        for ch in list(res):
            k = _local(ch.tag)
            if k in ("Name", "FieldType", "MaxLength", "IsPrimaryKey", "IsRequired", "Ordinal"):
                f[k] = (ch.text or "").strip() if ch.text else None

        if f:
            fields.append(f)
        if len(fields) >= limit:
            break

    # Sort by Ordinal if present
    def _ord(x: dict) -> int:
        try:
            return int(x.get("Ordinal") or 0)
        except Exception:
            return 0

    fields.sort(key=_ord)
    return fields
