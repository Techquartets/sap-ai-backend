"""
Shared OData anomaly detection used by live simulation and scheduled runs.
"""
from __future__ import annotations

import re
import traceback
from datetime import datetime
from typing import Any, Mapping

import requests

from ..models import DetectedAnomaly, Rule, RuleSimulation
from ..odata_builder import (
    build_odata_endpoint,
    build_param_string,
    extract_odata_records,
    infer_document_id,
    infer_secondary_id,
    pick_field,
)
from .sap_client import SAPClient


class AnomalyDetectionError(Exception):
    def __init__(self, message, *, status=400, extra=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.extra = extra or {}


def safe_float(value, default=0):
    try:
        return float(value)
    except Exception:
        return default


def parse_sap_date(date_str):
    """Convert SAP date strings to Python datetime.

    Supports:
    - /Date(XXXXXXXXXX)/  (ms epoch)
    - YYYY-MM-DD
    - YYYY-MM-DDTHH:MM:SS
    - YYYYMMDD
    """
    if not date_str:
        return None
    text = str(date_str).strip()
    if not text:
        return None

    # OData legacy /Date(ms)/
    ms_match = re.search(r"/Date\((-?\d+)\)/", text)
    if ms_match:
        return datetime.fromtimestamp(int(ms_match.group(1)) / 1000)

    cleaned = text.split(".")[0].replace("Z", "")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue

    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def calculate_risk_score(amount, change_type, record):
    risk_score = 50

    if amount > 500000:
        risk_score += 30
    elif amount > 250000:
        risk_score += 20
    elif amount > 100000:
        risk_score += 10

    if change_type in ["Amount", "Vendor", "PaymentTerms"]:
        risk_score += 15

    changed_time = record.get("ChangedOn", "")
    if "T23" in changed_time or "T22" in changed_time or "T00" in changed_time or "T01" in changed_time:
        risk_score += 10

    num_changes = int(record.get("ChangeCount", 1) or 1)
    if num_changes > 5:
        risk_score += 20
    elif num_changes > 3:
        risk_score += 10

    return min(risk_score, 100)


def calculate_duplicate_invoice_risk(
    amount,
    vendor,
    original_doc,
    duplicate_doc,
    original_status,
    duplicate_status,
    original_date,
    duplicate_date,
    record,
):
    risk_score = 50

    try:
        amount_val = float(amount) if amount else 0
        if amount_val >= 10000:
            risk_score += 35
        elif amount_val >= 5000:
            risk_score += 25
        elif amount_val >= 1000:
            risk_score += 15
        else:
            risk_score += 5
    except Exception:
        pass

    if original_status == "5" and duplicate_status == "5":
        risk_score += 10
    elif str(original_status) != str(duplicate_status):
        risk_score += 5
    else:
        risk_score += 20

    try:
        original_ts = parse_sap_date(original_date).timestamp() if parse_sap_date(original_date) else 0
        duplicate_ts = parse_sap_date(duplicate_date).timestamp() if parse_sap_date(duplicate_date) else 0
        if original_ts and duplicate_ts:
            gap_days = abs(original_ts - duplicate_ts) / 86400
            if gap_days <= 1:
                risk_score += 15
            elif gap_days <= 7:
                risk_score += 10
            elif gap_days <= 30:
                risk_score += 5
    except Exception:
        pass

    return min(risk_score, 100)


def run_rule_odata_detection(
    rule_id: str,
    params: Mapping[str, Any] | None = None,
    *,
    persist: bool = False,
    sim_id: str | None = None,
    endpoint_override: str | None = None,
    limit: int = 100,
) -> dict:
    """
    Fetch SAP OData for a rule and optionally persist DetectedAnomaly rows.

    Returns a dict shaped like the /sap/anomalies/detected/ JSON body (without HTTP).
    Raises AnomalyDetectionError for client/config errors.
    Raises requests.exceptions.RequestException for SAP connectivity issues.
    """
    params = dict(params or {})
    limit = min(max(int(limit or 100), 1), 1000)

    if not rule_id:
        raise AnomalyDetectionError(
            "rule_id is required so the matching OData endpoint can be resolved",
            status=400,
        )

    rule = Rule.objects.filter(id=rule_id).first()
    if not rule:
        raise AnomalyDetectionError(f"Rule '{rule_id}' not found", status=404)

    simulation = None
    if sim_id:
        simulation = RuleSimulation.objects.filter(sim_id=sim_id).first()

    client = SAPClient()
    dyn_param = build_param_string(params, rule)

    try:
        if endpoint_override:
            path = endpoint_override if endpoint_override.startswith("/") else f"/{endpoint_override}"
            if "/odata4/" not in path.lower():
                raise AnomalyDetectionError(
                    "Only OData V4 endpoints are supported (/sap/opu/odata4/...)",
                    status=400,
                    extra={"ruleId": rule_id, "ruleName": rule.name},
                )
            odata_meta = {
                "endpoint": path,
                "version": "v4",
                "ddl_name": rule.name,
                "service_binding": "",
                "service_definition": "",
            }
        else:
            odata_meta = build_odata_endpoint(rule, dyn_param)
    except ValueError as exc:
        raise AnomalyDetectionError(
            str(exc),
            status=400,
            extra={"ruleId": rule_id, "ruleName": rule.name},
        ) from exc

    odata_endpoint = odata_meta["endpoint"]
    odata_results = client.get(
        odata_endpoint,
        params={"$format": "json", "$top": limit},
    )
    odata_records = extract_odata_records(odata_results)

    created_count = 0
    updated_count = 0
    skipped_count = 0
    error_count = 0
    anomalies_data = []
    debug_info = [f"OData {odata_meta.get('version')} {odata_endpoint}"]

    for index, record in enumerate(odata_records):
        try:
            original_invoice = infer_document_id(record)
            duplicate_invoice = infer_secondary_id(record, original_invoice)

            if not original_invoice:
                skipped_count += 1
                debug_info.append(f"Skipped record {index}: document id not found")
                continue

            vendor = pick_field(
                record,
                ["Vendor", "VendorCode", "Supplier", "BusinessPartner", "lifnr"],
                "",
            )
            vendor_name = pick_field(
                record,
                ["VendorName", "SupplierName", "BusinessPartnerName", "CreatedBy", "ReleasedBy"],
                "Unknown",
            )
            amount = safe_float(
                pick_field(
                    record,
                    ["Amount", "InvoiceAmount", "DocumentAmount", "NetAmount", "NetValue"],
                    0,
                )
            )
            currency = pick_field(record, ["Currency", "DocumentCurrency", "waers"], "INR")
            document_date = pick_field(
                record,
                [
                    "OriginalDocumentDate",
                    "DocumentDate",
                    "PostingDate",
                    "InvoiceCreationDate",
                    "PODate",
                    "ReleaseDate",
                ],
            )
            detected_at = parse_sap_date(document_date) or datetime.now()

            looks_like_duplicate = bool(
                pick_field(
                    record,
                    ["OriginalInvoiceDoc", "DuplicateInvoiceDoc", "DuplicateCount"],
                )
            )
            if looks_like_duplicate:
                risk_score = calculate_duplicate_invoice_risk(
                    amount=amount,
                    vendor=vendor,
                    original_doc=original_invoice,
                    duplicate_doc=duplicate_invoice,
                    original_status=record.get("OriginalStatus"),
                    duplicate_status=record.get("DuplicateStatus"),
                    original_date=document_date,
                    duplicate_date=document_date,
                    record=record,
                )
            else:
                risk_score = calculate_risk_score(
                    amount,
                    pick_field(record, ["ChangeType", "ReleaseTCode"], ""),
                    record,
                )

            risk_level = (
                "CRITICAL"
                if risk_score >= 90
                else "HIGH"
                if risk_score >= 75
                else "MEDIUM"
                if risk_score >= 50
                else "LOW"
            )
            transaction_id = f"TXN-{original_invoice}-{duplicate_invoice}"

            if persist:
                anomaly, created = DetectedAnomaly.objects.get_or_create(
                    original_invoice_doc=original_invoice,
                    duplicate_invoice_doc=duplicate_invoice,
                    defaults={
                        "case_id": "",
                        "transaction_id": transaction_id,
                        "document_id": original_invoice,
                        "vendor_name": vendor_name,
                        "vendor_code": vendor,
                        "amount": amount,
                        "currency": currency,
                        "risk_score": risk_score,
                        "risk_level": risk_level,
                        "sap_module": rule.module or "FI",
                        "rule": rule,
                        "simulation": simulation,
                        "detected_at": detected_at,
                        "odata_source": record,
                    },
                )

                if not created:
                    anomaly.transaction_id = transaction_id
                    anomaly.document_id = original_invoice
                    anomaly.vendor_name = vendor_name
                    anomaly.vendor_code = vendor
                    anomaly.amount = amount
                    anomaly.currency = currency
                    anomaly.risk_score = risk_score
                    anomaly.risk_level = risk_level
                    anomaly.sap_module = rule.module or "FI"
                    anomaly.rule = rule
                    anomaly.simulation = simulation
                    anomaly.detected_at = detected_at
                    anomaly.odata_source = record
                    anomaly.updated_at = datetime.now()
                    anomaly.save()
                    updated_count += 1
                    debug_info.append(f"Updated: {anomaly.case_id}")
                else:
                    created_count += 1
                    debug_info.append(f"Created: {anomaly.case_id}")

                anomaly.refresh_from_db()
                anomalies_data.append(anomaly.to_dict())
            else:
                anomalies_data.append(
                    {
                        "id": index + 1,
                        "caseId": f"C-{index + 1:04d}",
                        "transactionId": transaction_id,
                        "document": original_invoice,
                        "duplicateDocument": duplicate_invoice or "",
                        "duplicate_invoice_doc": duplicate_invoice or "",
                        "vendor": vendor_name,
                        "vendorCode": vendor,
                        "amount": {"value": float(amount), "currency": currency},
                        "riskScore": risk_score,
                        "riskLevel": risk_level,
                        "sapModule": rule.module or "FI",
                        "detectedAt": (
                            detected_at.isoformat()
                            if hasattr(detected_at, "isoformat")
                            else str(detected_at)
                        ),
                        "ruleId": rule_id,
                        "ruleName": rule.name,
                        "simId": sim_id,
                        "reviewed": False,
                        "reviewedBy": None,
                        "reviewedAt": None,
                        "notes": None,
                        "raw": record,
                    }
                )
        except Exception as exc:
            error_count += 1
            debug_info.append(f"Error record {index}: {exc}")
            traceback.print_exc()

    return {
        "status": "success",
        "message": f"Processed {len(odata_records)} SAP records",
        "count": len(anomalies_data),
        "created": created_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "errors": error_count,
        "total_records": len(odata_records),
        "anomalies": anomalies_data,
        "ruleId": rule_id,
        "ruleName": rule.name,
        "odata": {
            "endpoint": odata_endpoint,
            "version": odata_meta.get("version"),
            "ddlName": odata_meta.get("ddl_name"),
            "serviceBinding": odata_meta.get("service_binding"),
            "serviceDefinition": odata_meta.get("service_definition"),
            "parameters": dyn_param,
        },
        "storage_status": {
            "stored_in_database": persist,
            "note": (
                "Stored in sap_detectedanomaly"
                if persist
                else "Display only; pass persist=1 to store"
            ),
            "created_new": created_count,
            "updated_existing": updated_count,
            "total_processed": len(anomalies_data),
        },
        "sample_fields": list(odata_records[0].keys()) if odata_records else [],
        "debug": debug_info[:20],
    }
