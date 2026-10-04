"""
Sanity checks that generated CDS artifacts stay consistent with the DDLS view name.
"""
from __future__ import annotations

import re
from typing import Any


def strip_cds_comments(cds_code: str | None) -> str:
    """Remove /* */, //, and -- comments so parsers ignore prose like 'above define view'."""
    if not cds_code:
        return ""
    no_block = re.sub(r"/\*[\s\S]*?\*/", " ", cds_code)
    no_line = re.sub(r"//[^\n]*", " ", no_block)
    return re.sub(r"--[^\n]*", " ", no_line)


def extract_ddl_name(cds_code: str | None) -> str | None:
    if not cds_code:
        return None
    # Identifier must start with a letter/underscore so comment lines like
    # "above define view\n  4. No aggregation" are not treated as the view name.
    match = re.search(
        r"\bdefine\s+(?:root\s+)?view(?:\s+entity)?\s+([A-Za-z_][A-Za-z0-9_]*)",
        strip_cds_comments(cds_code),
        re.IGNORECASE,
    )
    return match.group(1) if match else None


def extract_sql_view_name(cds_code: str | None) -> str | None:
    if not cds_code:
        return None
    match = re.search(
        r"@AbapCatalog\.sqlViewName\s*:\s*'([A-Za-z0-9_]+)'",
        cds_code,
        re.IGNORECASE,
    )
    return match.group(1) if match else None


def is_view_entity(cds_code: str | None) -> bool:
    if not cds_code:
        return False
    return bool(re.search(r"define\s+view\s+entity\b", cds_code, re.IGNORECASE))


def service_def_name(ddl_name: str) -> str:
    return f"{ddl_name}_SERVICED"


def service_binding_name(ddl_name: str) -> str:
    return f"{ddl_name}_SERVICEB"


def expected_filenames(ddl_name: str) -> dict[str, str]:
    """Filenames aligned with rule_agent _write_cds_artifacts conventions."""
    stem = (ddl_name or "zai_rule").lower()
    srvd = f"{stem}_serviced"
    srvb = f"{stem}_serviceb"
    return {
        "cds_code_filename": f"{stem}.ddls.asddls",
        "cds_baseinfo_filename": f"{stem}.ddls.baseinfo",
        "cds_xml_filename": f"{stem}.ddls.xml",
        "cds_srvd_srvdsrv_filename": f"{srvd}.srvd.srvdsrv",
        "cds_srvd_filename": f"{srvd}.srvd.xml",
        "cds_srvb_filename": f"{srvb}.srvb.xml",
        "cds_g4ba_filename": f"{srvb}.g4ba.xml",
    }


def _issue(code: str, message: str, artifact: str | None = None) -> dict[str, str]:
    item = {"code": code, "message": message}
    if artifact:
        item["artifact"] = artifact
    return item


def _has_content(value: Any) -> bool:
    return bool(value and str(value).strip())


def validate_cds_artifacts(
    *,
    cds_code: str | None,
    cds_baseinfo: str | None = None,
    cds_xml: str | None = None,
    cds_g4ba: str | None = None,
    cds_srvd: str | None = None,
    cds_srvd_srvdsrv: str | None = None,
    cds_srvb: str | None = None,
    cds_srvb_xml: str | None = None,
    cds_code_filename: str | None = None,
    cds_baseinfo_filename: str | None = None,
    cds_xml_filename: str | None = None,
    cds_g4ba_filename: str | None = None,
    cds_srvd_filename: str | None = None,
    cds_srvd_srvdsrv_filename: str | None = None,
    cds_srvb_filename: str | None = None,
    expected_rule_name: str | None = None,
    require_sql_suffix: bool = True,
) -> dict[str, Any]:
    """
    Validate that companion artifacts and filenames match the DDLS define-view name.

    Returns:
        { "ok": bool, "ddl_name": str|None, "sql_view_name": str|None, "issues": [...] }
    """
    issues: list[dict[str, str]] = []
    ddl_name = extract_ddl_name(cds_code)

    if not _has_content(cds_code):
        issues.append(_issue("missing_cds", "cdsCode is required", "cds_code"))
        return {
            "ok": False,
            "ddl_name": None,
            "sql_view_name": None,
            "issues": issues,
        }

    if not ddl_name:
        issues.append(
            _issue(
                "missing_define_view",
                "Could not extract define view / define view entity name from cdsCode",
                "cds_code",
            )
        )
        return {
            "ok": False,
            "ddl_name": None,
            "sql_view_name": None,
            "issues": issues,
        }

    sql_name = extract_sql_view_name(cds_code)
    classic = not is_view_entity(cds_code)

    if classic:
        if not sql_name:
            issues.append(
                _issue(
                    "missing_sql_view_name",
                    "Classic CDS view is missing @AbapCatalog.sqlViewName",
                    "cds_code",
                )
            )
        else:
            if sql_name.upper() == ddl_name.upper():
                issues.append(
                    _issue(
                        "sql_view_equals_ddl",
                        f"sqlViewName '{sql_name}' must differ from define view '{ddl_name}'",
                        "cds_code",
                    )
                )
            if len(sql_name) > 16:
                issues.append(
                    _issue(
                        "sql_view_too_long",
                        f"sqlViewName '{sql_name}' exceeds 16 characters",
                        "cds_code",
                    )
                )
            if require_sql_suffix and not sql_name.lower().endswith("_sql"):
                issues.append(
                    _issue(
                        "sql_view_suffix",
                        f"sqlViewName '{sql_name}' should end with _sql",
                        "cds_code",
                    )
                )

    expected_srvd = service_def_name(ddl_name)
    expected_srvb = service_binding_name(ddl_name)

    if _has_content(cds_xml):
        ddlname_match = re.search(
            r"<DDLNAME>\s*([A-Za-z0-9_]+)\s*</DDLNAME>",
            cds_xml,
            re.IGNORECASE,
        )
        if not ddlname_match:
            issues.append(
                _issue(
                    "xml_missing_ddlname",
                    "cdsXml is missing <DDLNAME>",
                    "cds_xml",
                )
            )
        elif ddlname_match.group(1).upper() != ddl_name.upper():
            issues.append(
                _issue(
                    "xml_ddlname_mismatch",
                    f"cdsXml <DDLNAME> is '{ddlname_match.group(1)}', expected '{ddl_name}'",
                    "cds_xml",
                )
            )

    if _has_content(cds_srvd_srvdsrv):
        if not re.search(
            rf"expose\s+{re.escape(ddl_name)}\b",
            cds_srvd_srvdsrv,
            re.IGNORECASE,
        ):
            issues.append(
                _issue(
                    "srvdsrv_expose_mismatch",
                    f"cdsSrvdSrvdsrv must expose '{ddl_name}'",
                    "cds_srvd_srvdsrv",
                )
            )
        if not re.search(
            rf"define\s+service\s+{re.escape(expected_srvd)}\b",
            cds_srvd_srvdsrv,
            re.IGNORECASE,
        ):
            issues.append(
                _issue(
                    "srvdsrv_service_mismatch",
                    f"cdsSrvdSrvdsrv service name should be '{expected_srvd}'",
                    "cds_srvd_srvdsrv",
                )
            )

    if _has_content(cds_srvd):
        # Legacy ADT shape embeds the DDLS view (cdsView=/entity=). Newer abapGit
        # LCL_OBJECT_SRVD metadata only names the service definition — the view
        # is exposed in .srvd.srvdsrv instead, so skip the view check for that shape.
        is_abapgit_srvd = bool(
            re.search(r'serializer\s*=\s*"LCL_OBJECT_SRVD"', cds_srvd, re.IGNORECASE)
            or re.search(r"<SRVD\b", cds_srvd, re.IGNORECASE)
        )
        if not is_abapgit_srvd:
            if not re.search(
                rf'(?:cdsView|entity)\s*=\s*["\']?{re.escape(ddl_name)}["\']?',
                cds_srvd,
                re.IGNORECASE,
            ) and not re.search(
                rf"<NAME>\s*{re.escape(ddl_name)}\s*</NAME>",
                cds_srvd,
                re.IGNORECASE,
            ):
                if not re.search(rf"\b{re.escape(ddl_name)}\b", cds_srvd, re.IGNORECASE):
                    issues.append(
                        _issue(
                            "srvd_view_mismatch",
                            f"cdsSrvd should reference DDLS view '{ddl_name}'",
                            "cds_srvd",
                        )
                    )
        if not re.search(rf"\b{re.escape(expected_srvd)}\b", cds_srvd, re.IGNORECASE):
            issues.append(
                _issue(
                    "srvd_service_mismatch",
                    f"cdsSrvd should reference service '{expected_srvd}'",
                    "cds_srvd",
                )
            )

    binding_body = cds_srvb if _has_content(cds_srvb) else cds_srvb_xml
    if _has_content(binding_body):
        if not re.search(rf"\b{re.escape(expected_srvb)}\b", binding_body, re.IGNORECASE):
            issues.append(
                _issue(
                    "srvb_binding_mismatch",
                    f"cdsSrvb should reference binding '{expected_srvb}'",
                    "cds_srvb",
                )
            )
        if not re.search(rf"\b{re.escape(expected_srvd)}\b", binding_body, re.IGNORECASE):
            issues.append(
                _issue(
                    "srvb_service_mismatch",
                    f"cdsSrvb should reference service '{expected_srvd}'",
                    "cds_srvb",
                )
            )

    if _has_content(cds_g4ba):
        group_match = re.search(
            r"<GROUP_ID>\s*([A-Za-z0-9_]+)\s*</GROUP_ID>",
            cds_g4ba,
            re.IGNORECASE,
        )
        if group_match and group_match.group(1).upper() != expected_srvb.upper():
            issues.append(
                _issue(
                    "g4ba_group_mismatch",
                    f"cdsG4ba GROUP_ID is '{group_match.group(1)}', expected '{expected_srvb}'",
                    "cds_g4ba",
                )
            )
        elif not group_match and not re.search(
            rf"\b{re.escape(expected_srvb)}\b", cds_g4ba, re.IGNORECASE
        ):
            issues.append(
                _issue(
                    "g4ba_binding_mismatch",
                    f"cdsG4ba should reference '{expected_srvb}'",
                    "cds_g4ba",
                )
            )

    expected_names = expected_filenames(ddl_name)
    filename_map = {
        "cds_code_filename": cds_code_filename,
        "cds_baseinfo_filename": cds_baseinfo_filename,
        "cds_xml_filename": cds_xml_filename,
        "cds_g4ba_filename": cds_g4ba_filename,
        "cds_srvd_filename": cds_srvd_filename,
        "cds_srvd_srvdsrv_filename": cds_srvd_srvdsrv_filename,
        "cds_srvb_filename": cds_srvb_filename,
    }
    # Only enforce filename when corresponding content (or always for code) is present
    content_gate = {
        "cds_code_filename": True,
        "cds_baseinfo_filename": _has_content(cds_baseinfo),
        "cds_xml_filename": _has_content(cds_xml),
        "cds_g4ba_filename": _has_content(cds_g4ba),
        "cds_srvd_filename": _has_content(cds_srvd),
        "cds_srvd_srvdsrv_filename": _has_content(cds_srvd_srvdsrv),
        "cds_srvb_filename": _has_content(cds_srvb) or _has_content(cds_srvb_xml),
    }
    for key, expected in expected_names.items():
        actual = (filename_map.get(key) or "").strip()
        if not content_gate.get(key):
            continue
        if not actual:
            issues.append(
                _issue(
                    "missing_filename",
                    f"{key} is missing; expected '{expected}'",
                    key,
                )
            )
        elif actual.lower() != expected.lower():
            issues.append(
                _issue(
                    "filename_mismatch",
                    f"{key} is '{actual}', expected '{expected}'",
                    key,
                )
            )

    if expected_rule_name and expected_rule_name.upper() != ddl_name.upper():
        issues.append(
            _issue(
                "rule_name_mismatch",
                f"Rule name '{expected_rule_name}' does not match define view '{ddl_name}'",
                "rule_name",
            )
        )

    return {
        "ok": len(issues) == 0,
        "ddl_name": ddl_name,
        "sql_view_name": sql_name,
        "issues": issues,
    }
