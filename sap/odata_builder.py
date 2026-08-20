"""
Build SAP OData V4 URLs from a stored Rule and parse OData JSON responses.
"""
from __future__ import annotations

import re
from typing import Any

from .cds_sanity import extract_ddl_name, service_binding_name, service_def_name


IGNORED_QUERY_KEYS = {
    "limit",
    "rule_id",
    "sim_id",
    "persist",
    "$format",
    "$top",
    "odata_endpoint",
    "odata_version",
}


def resolve_ddl_name(rule) -> str | None:
    """DDLS / entity name from CDS source, then rule.name."""
    name = extract_ddl_name(getattr(rule, "cds_code", None))
    if name:
        return name
    raw = (getattr(rule, "name", None) or getattr(rule, "rule_name", None) or "").strip()
    if raw and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", raw):
        return raw
    return None


def extract_odata_records(payload: Any) -> list[dict]:
    """Normalize OData JSON to a list of dicts (V4 ``value`` preferred)."""
    if payload is None:
        return []
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []

    value = payload.get("value")
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]

    # Legacy fallback shapes (some gateways still wrap results this way)
    d = payload.get("d")
    if isinstance(d, list):
        return [row for row in d if isinstance(row, dict)]
    if isinstance(d, dict):
        results = d.get("results")
        if isinstance(results, list):
            return [row for row in results if isinstance(row, dict)]
        if d.get("__metadata") or any(k for k in d.keys() if not str(k).startswith("__")):
            return [d]

    results = payload.get("results")
    if isinstance(results, list):
        return [row for row in results if isinstance(row, dict)]

    return []


def _param_defaults_from_cds(cds_code: str | None) -> dict[str, str]:
    if not cds_code:
        return {}
    defaults: dict[str, str] = {}
    pattern = re.compile(
        r"@Consumption\.defaultValue\s*:\s*'([^']+)'\s*(?:@[^\n]+\s*)*([A-Za-z_][A-Za-z0-9_]*)\s*:",
        re.IGNORECASE,
    )
    for match in pattern.finditer(cds_code):
        defaults[match.group(2)] = match.group(1)
    return defaults


def _param_defaults_from_dynamic(dynamic_parameters: Any) -> dict[str, str]:
    if not dynamic_parameters:
        return {}
    parsed = dynamic_parameters
    if isinstance(parsed, str):
        return {}
    listing = []
    if isinstance(parsed, dict):
        listing = parsed.get("LIST") or parsed.get("list") or []
        if isinstance(parsed.get("PARAMETERS"), dict):
            listing = parsed["PARAMETERS"].get("LIST") or listing
    elif isinstance(parsed, list):
        listing = parsed
    defaults: dict[str, str] = {}
    for item in listing or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("NAME")
        value = (
            item.get("defaultValue")
            or item.get("default")
            or item.get("value")
            or item.get("DEFAULT")
        )
        if name and value not in (None, ""):
            defaults[str(name)] = str(value)
    return defaults


def default_cds_params(rule) -> dict[str, str]:
    """
    Parameter values to send when the UI does not supply them.
    Priority: @Consumption.defaultValue → dynamic_parameters → amount threshold.
    """
    defaults = {}
    defaults.update(_param_defaults_from_cds(getattr(rule, "cds_code", None)))
    defaults.update(_param_defaults_from_dynamic(getattr(rule, "dynamic_parameters", None)))

    thresholds = getattr(rule, "thresholds", None) or {}
    amount = thresholds.get("amountThreshold") if isinstance(thresholds, dict) else None
    if amount not in (None, "", 0, "0"):
        for key in list(defaults.keys()) or ["p_po_value"]:
            if re.search(r"(value|amount|threshold|netwr)", key, re.IGNORECASE):
                defaults.setdefault(key, str(amount))
        if not defaults:
            defaults["p_po_value"] = str(amount)
    return defaults


def format_sap_param(key: str, value: Any) -> str | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    if not text:
        return None

    from datetime import datetime

    try:
        parsed = datetime.strptime(text, "%Y-%m-%d")
        sap_dt = parsed.strftime("%Y-%m-%dT00:00:00")
        return f"{key}=datetime'{sap_dt}'"
    except ValueError:
        pass

    if "T" in text and ":" in text:
        return f"{key}=datetime'{text}'"

    if text.replace(".", "", 1).replace("-", "", 1).isdigit():
        return f"{key}={text}"

    return f"{key}='{text}'"


def build_param_string(request_get, rule=None) -> str:
    """Merge rule defaults with request query params into a CDS key string."""
    merged: dict[str, Any] = {}
    if rule is not None:
        merged.update(default_cds_params(rule))

    if request_get is not None:
        for key, value in request_get.items():
            if key in IGNORED_QUERY_KEYS:
                continue
            if value in (None, ""):
                continue
            merged[key] = value

    parts = []
    for key, value in merged.items():
        formatted = format_sap_param(key, value)
        if formatted:
            parts.append(formatted)
    return ",".join(parts)


def build_odata_endpoint(rule, dyn_param: str = "") -> dict[str, str]:
    """
    Always build an OData V4 service-binding URL:

      /sap/opu/odata4/sap/{binding}/srvd_a2x/sap/{serviced}/0001/{ENTITY}({params})/Set
    """
    ddl_name = resolve_ddl_name(rule)
    if not ddl_name:
        raise ValueError("Could not resolve CDS view name for this rule")

    binding = service_binding_name(ddl_name).lower()
    serviced = service_def_name(ddl_name).lower()
    entity_path = f"{ddl_name}({dyn_param})/Set" if dyn_param else f"{ddl_name}/Set"

    endpoint = (
        f"/sap/opu/odata4/sap/{binding}/srvd_a2x/sap/{serviced}/0001/"
        f"{entity_path}"
    )
    return {
        "endpoint": endpoint,
        "version": "v4",
        "ddl_name": ddl_name,
        "service_binding": binding,
        "service_definition": serviced,
    }


def pick_field(record: dict, candidates: list[str], default=None):
    if not isinstance(record, dict):
        return default
    for field in candidates:
        value = record.get(field)
        if value not in (None, "", "null"):
            return value
    return default


def infer_document_id(record: dict) -> str | None:
    return pick_field(record, [
        "OriginalInvoiceDoc",
        "InvoiceDocNumber",
        "AccountingDocument",
        "DocumentNumber",
        "InvoiceNumber",
        "PurchaseOrder",
        "SalesOrder",
        "ebeln",
        "belnr",
        "vbeln",
        "Document",
        "document_id",
    ])


def infer_secondary_id(record: dict, document_id: str | None) -> str:
    secondary = pick_field(record, [
        "DuplicateInvoiceDoc",
        "DuplicateDocument",
        "ReferenceInvoice",
        "ChangeDocNumber",
        "POLineItem",
        "ebelp",
        "buzei",
    ])
    if secondary:
        return str(secondary)
    if document_id:
        return f"{document_id}-HIT"
    return "HIT"
