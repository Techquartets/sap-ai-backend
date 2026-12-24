"""
Rule Management API endpoints for CRUD operations on fraud detection rules
"""
import json
import re
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.core.paginator import Paginator
from django.db.models import Q
from uuid import uuid4
from datetime import datetime

from .models import Rule, RuleSimulation
from .cds_sanity import (
    expected_filenames,
    service_binding_name,
    service_def_name,
    validate_cds_artifacts,
)


def _strip_cds_comments(cds_code):
    """Remove /* */, //, and -- comments before parsing define-view names."""
    if not cds_code:
        return ""
    no_block = re.sub(r"/\*[\s\S]*?\*/", " ", cds_code)
    no_line = re.sub(r"//[^\n]*", " ", no_block)
    return re.sub(r"--[^\n]*", " ", no_line)


def _extract_cds_view_name(cds_code, cds_code_filename=None):
    """Extract CDS view name from source or filename stem."""
    if cds_code:
        # Strip comments first — guardrail prose often contains "define view"
        # followed by a numbered list item (e.g. "4. No aggregation").
        match = re.search(
            r"\bdefine\s+(?:root\s+)?view(?:\s+entity)?\s+([A-Za-z_][A-Za-z0-9_]*)",
            _strip_cds_comments(cds_code),
            re.IGNORECASE,
        )
        if match:
            return match.group(1)

    if cds_code_filename:
        stem = re.sub(
            r"\.(ddls\.)?(asddls|baseinfo|xml)$",
            "",
            cds_code_filename,
            flags=re.IGNORECASE,
        )
        stem = stem.split("/")[-1].strip()
        # Ignore numeric-only stems (e.g. "4.ddls.asddls") — not a real DDLS name.
        if stem and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", stem):
            return stem

    return None


def _extract_artifact_ddl_bases(artifacts):
    """
    Collect DDLS / expose base names embedded in companion artifacts.
    These can diverge from define view when the rule agent truncates names.
    """
    bases = []
    cds_xml = (artifacts or {}).get("cds_xml") or ""
    xml_match = re.search(
        r"<DDLNAME>\s*([A-Za-z_][A-Za-z0-9_]*)\s*</DDLNAME>",
        cds_xml,
        re.IGNORECASE,
    )
    if xml_match:
        bases.append(xml_match.group(1))

    srvdsrv = (artifacts or {}).get("cds_srvd_srvdsrv") or ""
    expose_match = re.search(
        r"expose\s+([A-Za-z_][A-Za-z0-9_]*)\b",
        srvdsrv,
        re.IGNORECASE,
    )
    if expose_match:
        bases.append(expose_match.group(1))

    # De-dupe case-insensitively, longest first (safe for sequential replace).
    seen = set()
    unique = []
    for name in sorted(bases, key=len, reverse=True):
        key = name.upper()
        if key not in seen:
            seen.add(key)
            unique.append(name)
    return unique


def _extract_sql_view_name(cds_code):
    """Extract @AbapCatalog.sqlViewName value from CDS source."""
    if not cds_code:
        return None
    match = re.search(
        r"@AbapCatalog\.sqlViewName\s*:\s*'([A-Za-z0-9_]+)'",
        cds_code,
        re.IGNORECASE,
    )
    return match.group(1) if match else None


def _unique_rule_name(base_name):
    """
    Return base_name if unused; otherwise base_name_1, base_name_2, ...
    Matching is case-insensitive against Rule.name.
    """
    base = (base_name or "").strip() or "ZAI_RULE"
    if not Rule.objects.filter(name__iexact=base).exists():
        return base

    pattern = re.compile(rf"^{re.escape(base)}(?:_(\d+))?$", re.IGNORECASE)
    max_n = 0
    for existing in Rule.objects.filter(name__istartswith=base).values_list("name", flat=True):
        match = pattern.match(existing or "")
        if not match:
            continue
        suffix = match.group(1)
        if suffix is None:
            # Exact base counts as taken (max_n stays >= 0)
            continue
        max_n = max(max_n, int(suffix))

    return f"{base}_{max_n + 1}"


def _make_sql_view_name(unique_view_name):
    """
    Build a sqlViewName that differs from the DDLS name and fits in 16 chars.
    Pattern: <truncated_prefix>[_N]_sql
    """
    view = (unique_view_name or "ZAI_RULE").strip()
    sql_suffix = "_sql"

    numbered = re.match(r"^(.*)_(\d+)$", view)
    if numbered:
        base, n = numbered.group(1), numbered.group(2)
        # prefix + n + _sql <= 16
        room = 16 - len(sql_suffix) - len(n)
        prefix = base[:max(1, room)].rstrip("_")
        sql_name = f"{prefix}{n}{sql_suffix}"
    else:
        room = 16 - len(sql_suffix)
        prefix = view[:max(1, room)].rstrip("_")
        sql_name = f"{prefix}{sql_suffix}"

    sql_name = sql_name[:16]
    # SAP requires sqlViewName != define view name
    if sql_name.upper() == view.upper():
        sql_name = (view[:11].rstrip("_") + "X_sql")[:16]
    return sql_name


def _rewrite_cds_code(cds_code, old_view, new_view, new_sql):
    """
    Rewrite define view / define view entity name and sqlViewName annotation.
    sqlViewName (_sql) is applied only for classic CDS views (not view entities).
    """
    if not cds_code:
        return cds_code

    updated = cds_code
    is_view_entity = bool(
        re.search(r"define\s+view\s+entity\b", updated, re.IGNORECASE)
    )

    if not is_view_entity and new_sql:
        if re.search(r"@AbapCatalog\.sqlViewName\s*:\s*'[^']*'", updated, re.IGNORECASE):
            updated = re.sub(
                r"(@AbapCatalog\.sqlViewName\s*:\s*')([^']*)(')",
                rf"\g<1>{new_sql}\g<3>",
                updated,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            updated = re.sub(
                r"(define\s+view\s+)",
                f"@AbapCatalog.sqlViewName: '{new_sql}'\n\\1",
                updated,
                count=1,
                flags=re.IGNORECASE,
            )

    # Rename define view identifier
    if old_view and new_view and old_view.upper() != new_view.upper():
        updated = re.sub(
            rf"(define\s+view(?:\s+entity)?\s+){re.escape(old_view)}\b",
            rf"\g<1>{new_view}",
            updated,
            count=1,
            flags=re.IGNORECASE,
        )
        updated = re.sub(
            rf"\b{re.escape(old_view)}\b",
            new_view,
            updated,
            flags=re.IGNORECASE,
        )

    return updated


def _artifact_filenames_for_view(view_name):
    """Standard lowercase artifact filenames aligned with rule_agent conventions."""
    return expected_filenames(view_name or "ZAI_RULE")


def _rename_identifiers_in_text(text, old_view, unique_view, old_sql, new_sql):
    """
    Rename DDLS / sqlViewName / *_SERVICED / *_SERVICEB identifiers in companion text.
    Service suffixes are replaced first; bare view uses word boundaries so
    already-renamed ``VIEW_1_SERVICED`` is not rewritten again.
    """
    if not text:
        return text

    updated = text
    if old_view and unique_view and old_view.upper() != unique_view.upper():
        old_srvd = service_def_name(old_view)
        new_srvd = service_def_name(unique_view)
        old_srvb = service_binding_name(old_view)
        new_srvb = service_binding_name(unique_view)

        updated = re.sub(re.escape(old_srvd), new_srvd, updated, flags=re.IGNORECASE)
        updated = re.sub(re.escape(old_srvb), new_srvb, updated, flags=re.IGNORECASE)
        updated = re.sub(
            rf"\b{re.escape(old_view)}\b",
            unique_view,
            updated,
            flags=re.IGNORECASE,
        )

    if old_sql and new_sql and old_sql.upper() != new_sql.upper():
        updated = re.sub(
            rf"\b{re.escape(old_sql)}\b",
            new_sql,
            updated,
            flags=re.IGNORECASE,
        )

    return updated


def _rewrite_rule_artifacts(cds_code, artifacts, old_view, unique_view):
    """
    Apply unique DDLS name + sqlViewName (_sql) across CDS and companion artifacts.
    Returns (rewritten_cds, rewritten_artifacts, filenames_dict, new_sql).

    Also rewrites truncated/mismatched artifact bases (e.g. XML DDLNAME
    ZAI_PO_CREATOR when define view is ZAI_PO_CREATOR_APPR) onto unique_view.
    """
    new_sql = _make_sql_view_name(unique_view)
    old_sql = _extract_sql_view_name(cds_code)

    # Bases to rename → unique_view (longest first to avoid partial collisions).
    rename_bases = []
    for candidate in [old_view, *_extract_artifact_ddl_bases(artifacts)]:
        if not candidate:
            continue
        if candidate.upper() == (unique_view or "").upper():
            continue
        if candidate.upper() not in {b.upper() for b in rename_bases}:
            rename_bases.append(candidate)
    rename_bases.sort(key=len, reverse=True)

    rewritten_cds = _rewrite_cds_code(
        cds_code, old_view, unique_view, new_sql
    )
    for base in rename_bases:
        rewritten_cds = _rename_identifiers_in_text(
            rewritten_cds, base, unique_view, old_sql, new_sql
        )

    rewritten = {}
    for key, value in (artifacts or {}).items():
        if not value:
            rewritten[key] = value
            continue
        updated = value
        for base in rename_bases:
            updated = _rename_identifiers_in_text(
                updated, base, unique_view, old_sql, new_sql
            )
        # sqlViewName may still need updating even when DDL base was already unique
        if not rename_bases and old_sql and new_sql and old_sql.upper() != new_sql.upper():
            updated = _rename_identifiers_in_text(
                updated, unique_view, unique_view, old_sql, new_sql
            )
        rewritten[key] = updated

    # Ensure sql annotation is updated even when define-view name was already unique
    if not rename_bases or (old_view or "").upper() == (unique_view or "").upper():
        rewritten_cds = _rewrite_cds_code(
            rewritten_cds, unique_view, unique_view, new_sql
        )

    filenames = _artifact_filenames_for_view(unique_view)
    return rewritten_cds, rewritten, filenames, new_sql


@csrf_exempt
@require_http_methods(["GET", "POST"])
def rules_list(request):
    """
    GET: List all rules with filtering, search, and pagination
    POST: Create a new rule
    """
    try:
        if request.method == "GET":
            # Get query parameters
            status = request.GET.get('status')
            module = request.GET.get('module')
            risk = request.GET.get('risk')
            search = request.GET.get('search', '')
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            
            # Start with all rules
            queryset = Rule.objects.all()
            
            # Apply filters
            if status:
                queryset = queryset.filter(status=status)
            if module:
                queryset = queryset.filter(module=module)
            if risk:
                queryset = queryset.filter(risk=risk)
            if search:
                queryset = queryset.filter(Q(name__icontains=search) | Q(description__icontains=search))
            
            # Sort by created_date descending
            queryset = queryset.order_by('-created_date')
            
            # Paginate
            paginator = Paginator(queryset, page_size)
            page_obj = paginator.get_page(page)
            
            # Serialize rules with simulation history
            rules_data = []
            for rule in page_obj:
                rule_dict = rule.to_dict()
                # Get simulation history
                sims = rule.simulations.all().order_by('-run_at')
                rule_dict['simulationHistory'] = [sim.to_dict() for sim in sims]
                rules_data.append(rule_dict)
            
            return JsonResponse({
                'status': 'success',
                'data': rules_data,
                'pagination': {
                    'total': paginator.count,
                    'pages': paginator.num_pages,
                    'current_page': page,
                    'page_size': page_size,
                }
            })
        
        # POST: Create new rule
        else:
            body = json.loads(request.body)
            print("DEBUG: POST /sap/rules/ body:", body)  # Debug log
            
            # Generate ID if not provided
            rule_id = body.get('id') or f"RULE-{uuid4().hex[:12].upper()}"

            cds_code = body.get('cdsCode', '') or ''
            cds_code_filename = (body.get("cdsCodeFilename") or "").lower() or None
            old_view = (
                _extract_cds_view_name(cds_code, cds_code_filename)
                or (body.get('name') or '').strip()
                or "ZAI_RULE"
            )
            unique_name = _unique_rule_name(old_view)

            artifact_contents = {
                "cds_baseinfo": body.get('cdsBaseinfo', '') or '',
                "cds_xml": body.get('cdsXml', '') or '',
                "cds_srvd": body.get('cdsSrvd') or '',
                "cds_srvd_srvdsrv": body.get('cdsSrvdSrvdsrv') or '',
                "cds_srvb": body.get('cdsSrvb') or '',
                "cds_srvb_xml": body.get('cdsSrvbXml') or body.get('cdsSrvb') or '',
                "cds_g4ba": body.get('cdsG4ba') or '',
            }
            cds_code, artifact_contents, filenames, new_sql = _rewrite_rule_artifacts(
                cds_code, artifact_contents, old_view, unique_name
            )
            print(
                f"DEBUG: CDS rename {old_view} -> {unique_name}, "
                f"sqlViewName={new_sql}"
            )

            sanity = validate_cds_artifacts(
                cds_code=cds_code,
                cds_baseinfo=artifact_contents.get("cds_baseinfo"),
                cds_xml=artifact_contents.get("cds_xml"),
                cds_g4ba=artifact_contents.get("cds_g4ba"),
                cds_srvd=artifact_contents.get("cds_srvd"),
                cds_srvd_srvdsrv=artifact_contents.get("cds_srvd_srvdsrv"),
                cds_srvb=artifact_contents.get("cds_srvb"),
                cds_srvb_xml=artifact_contents.get("cds_srvb_xml"),
                cds_code_filename=filenames.get("cds_code_filename"),
                cds_baseinfo_filename=filenames.get("cds_baseinfo_filename"),
                cds_xml_filename=filenames.get("cds_xml_filename"),
                cds_g4ba_filename=filenames.get("cds_g4ba_filename"),
                cds_srvd_filename=filenames.get("cds_srvd_filename"),
                cds_srvd_srvdsrv_filename=filenames.get("cds_srvd_srvdsrv_filename"),
                cds_srvb_filename=filenames.get("cds_srvb_filename"),
                expected_rule_name=unique_name,
                require_sql_suffix=True,
            )
            if not sanity["ok"]:
                return JsonResponse({
                    "status": "error",
                    "message": "CDS artifact sanity check failed",
                    "ddlName": sanity.get("ddl_name"),
                    "sqlViewName": sanity.get("sql_view_name"),
                    "issues": sanity.get("issues", []),
                }, status=400)
            
            # Create rule
            rule = Rule.objects.create(
                id=rule_id,
                name=unique_name,
                rule_name=unique_name,
                description=body.get('description', ''),
                status=body.get('status', 'DRAFT'),
                lifecycle=body.get('lifecycle', 'DRAFT'),
                module=body.get('module', 'FI'),
                risk=body.get('risk', 'MEDIUM'),
                version=body.get('version', '1.0.0'),
                origin=body.get('origin', 'API'),
                thresholds=body.get('thresholds', {}),
                dynamic_parameters=body.get('dynamicParameters', {}),
                cds_code=cds_code,
                cds_baseinfo=artifact_contents.get("cds_baseinfo") or '',
                cds_xml=artifact_contents.get("cds_xml") or '',
                cds_srvd=artifact_contents.get("cds_srvd") or None,
                cds_srvd_srvdsrv=artifact_contents.get("cds_srvd_srvdsrv") or None,
                cds_srvb=artifact_contents.get("cds_srvb") or None,
                cds_srvb_xml=artifact_contents.get("cds_srvb_xml") or None,
                cds_g4ba=artifact_contents.get("cds_g4ba") or None,
                cds_code_filename=filenames["cds_code_filename"],
                cds_baseinfo_filename=filenames["cds_baseinfo_filename"],
                cds_xml_filename=filenames["cds_xml_filename"],
                cds_g4ba_filename=filenames["cds_g4ba_filename"],
                cds_srvd_filename=filenames["cds_srvd_filename"],
                cds_srvd_srvdsrv_filename=filenames["cds_srvd_srvdsrv_filename"],
                cds_srvb_filename=filenames["cds_srvb_filename"],
                created_by=body.get('createdBy', 'API'),
                deployed_env=body.get('deployedEnv'),
            )
            
            return JsonResponse({
                'status': 'success',
                'message': 'Rule created successfully',
                'data': rule.to_dict()
            }, status=201)
    
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON'}, status=400)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["GET", "PUT", "DELETE"])
def rule_detail(request, rule_id):
    """
    GET: Get a single rule with simulation history
    PUT: Update a rule
    DELETE: Delete a rule
    """
    try:
        rule = Rule.objects.get(id=rule_id)
    except Rule.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Rule not found'}, status=404)
    
    try:
        if request.method == "GET":
            rule_dict = rule.to_dict()
            # Include full simulation history
            sims = rule.simulations.all().order_by('-run_at')
            rule_dict['simulationHistory'] = [sim.to_dict() for sim in sims]
            return JsonResponse({'status': 'success', 'data': rule_dict})
        
        elif request.method == "PUT":
            body = json.loads(request.body)
            
            # Update fields
            if 'name' in body:
                rule.name = body['name']
            if 'description' in body:
                rule.description = body['description']
            if 'status' in body:
                rule.status = body['status']
            if 'lifecycle' in body:
                rule.lifecycle = body['lifecycle']
            if 'module' in body:
                rule.module = body['module']
            if 'risk' in body:
                rule.risk = body['risk']
            if 'version' in body:
                rule.version = body['version']
            if 'thresholds' in body:
                rule.thresholds = body['thresholds']
            if 'cdsCode' in body:
                rule.cds_code = body['cdsCode']
            if 'cdsBaseinfo' in body:
                rule.cds_baseinfo = body['cdsBaseinfo']
            if 'cdsXml' in body:
                rule.cds_xml = body['cdsXml']
            if 'deployedEnv' in body:
                rule.deployed_env = body['deployedEnv']
            if 'activatedAt' in body and body['activatedAt']:
                rule.activated_at = datetime.fromisoformat(body['activatedAt'].replace('Z', '+00:00'))
            if 'dynamicParameters' in body:
                rule.dynamic_parameters = body['dynamicParameters']
            if 'cdsSrvd' in body and body.get('cdsSrvd'):
                rule.cds_srvd = body['cdsSrvd']
            if 'cdsSrvdSrvdsrv' in body and body.get('cdsSrvdSrvdsrv'):
                rule.cds_srvd_srvdsrv = body['cdsSrvdSrvdsrv']
            if 'cdsSrvb' in body and body.get('cdsSrvb'):
                rule.cds_srvb = body['cdsSrvb']
            if 'cdsSrvbXml' in body and body.get('cdsSrvbXml'):
                rule.cds_srvb_xml = body['cdsSrvbXml']
            if 'cdsG4ba' in body and body.get('cdsG4ba'):
                rule.cds_g4ba = body['cdsG4ba']
            if 'cdsCodeFilename' in body:
                val = body.get('cdsCodeFilename') or None
                rule.cds_code_filename = val.lower() if val else None
            if 'cdsBaseinfoFilename' in body:
                val = body.get('cdsBaseinfoFilename') or None
                rule.cds_baseinfo_filename = val.lower() if val else None
            if 'cdsXmlFilename' in body:
                val = body.get('cdsXmlFilename') or None
                rule.cds_xml_filename = val.lower() if val else None
            if 'cdsG4baFilename' in body:
                val = body.get('cdsG4baFilename') or None
                rule.cds_g4ba_filename = val.lower() if val else None
            if 'cdsSrvdFilename' in body:
                val = body.get('cdsSrvdFilename') or None
                rule.cds_srvd_filename = val.lower() if val else None
            if 'cdsSrvdSrvdsrvFilename' in body:
                val = body.get('cdsSrvdSrvdsrvFilename') or None
                rule.cds_srvd_srvdsrv_filename = val.lower() if val else None
            if 'cdsSrvbFilename' in body:
                val = body.get('cdsSrvbFilename') or None
                rule.cds_srvb_filename = val.lower() if val else None

            rule.save()
            
            rule_dict = rule.to_dict()
            sims = rule.simulations.all().order_by('-run_at')
            rule_dict['simulationHistory'] = [sim.to_dict() for sim in sims]
            
            return JsonResponse({
                'status': 'success',
                'message': 'Rule updated successfully',
                'data': rule_dict
            })
        
        elif request.method == "DELETE":
            rule.delete()
            return JsonResponse({
                'status': 'success',
                'message': 'Rule deleted successfully'
            })
    
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON'}, status=400)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def run_simulation(request, rule_id):
    """
    Run a simulation for a rule and save results
    """
    try:
        rule = Rule.objects.get(id=rule_id)
    except Rule.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Rule not found'}, status=404)
    
    try:
        body = json.loads(request.body)
        
        # Create simulation result
        sim_id = f"SIM-{uuid4().hex[:12].upper()}"
        simulation = RuleSimulation.objects.create(
            rule=rule,
            sim_id=sim_id,
            environment=body.get('environment', 'QA'),
            mode=body.get('mode', 'test'),
            transactions_scanned=body.get('transactionsScanned', 0),
            false_positive_rate=body.get('falsePositiveRate', 0.0),
            performance=body.get('performance', '< 90ms'),
            anomalies_detected=body.get('anomaliesDetected', 0),
            date_from=body.get('dateFrom'),
            date_to=body.get('dateTo'),
        )
        
        # Update rule status to SIMULATION if not already
        if rule.status == 'DRAFT':
            rule.status = 'SIMULATION'
            rule.lifecycle = 'SIMULATION'
            rule.save()
        
        return JsonResponse({
            'status': 'success',
            'message': 'Simulation created successfully',
            'data': simulation.to_dict()
        }, status=201)
    
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON'}, status=400)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def activate_rule(request, rule_id):
    """
    Activate a rule (mark as ACTIVE and set activatedAt timestamp)
    """
    try:
        rule = Rule.objects.get(id=rule_id)
    except Rule.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Rule not found'}, status=404)
    
    try:
        # Check if rule has simulations
        if not rule.simulations.exists():
            return JsonResponse({
                'status': 'error',
                'message': 'Rule must have at least one simulation before activation'
            }, status=400)
        
        rule.status = 'ACTIVE'
        rule.lifecycle = 'ACTIVE'
        rule.activated_at = datetime.now()
        rule.save()
        
        rule_dict = rule.to_dict()
        sims = rule.simulations.all().order_by('-run_at')
        rule_dict['simulationHistory'] = [sim.to_dict() for sim in sims]
        
        return JsonResponse({
            'status': 'success',
            'message': 'Rule activated successfully',
            'data': rule_dict
        })
    
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


"""
views.py
Deploy CDS rules directly to GitHub using GitHub REST API.
Designed for Render/Vercel/serverless environments.

No local git repo.
No git clone.
No subprocess.
No filesystem dependency.
"""
import os
import re
import json
import base64
import requests
# =============================================================================
# GitHub Configuration
# Store these in Render Environment Variables
# =============================================================================

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

GITHUB_OWNER = os.getenv("GITHUB_OWNER")

GITHUB_REPO = os.getenv("GITHUB_REPO")

GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")


# =============================================================================
# GitHub Helper Functions
# =============================================================================

def get_github_headers():
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json"
    }


def get_existing_file_sha(path):
    """
    Check whether file already exists in GitHub.
    If exists -> return SHA.
    Else -> return None.
    """

    url = (
        f"https://api.github.com/repos/"
        f"{GITHUB_OWNER}/{GITHUB_REPO}/contents/{path}"
    )

    response = requests.get(
        url,
        headers=get_github_headers()
    )

    if response.status_code == 200:
        return response.json().get("sha")

    return None


def push_file_to_github(path, content, commit_message):
    """
    Create or update file in GitHub repo.
    """

    url = (
        f"https://api.github.com/repos/"
        f"{GITHUB_OWNER}/{GITHUB_REPO}/contents/{path}"
    )

    try:
        encoded_content = base64.b64encode(
            content.encode("utf-8")
        ).decode("utf-8")
    except Exception as e:
        # Return a mock response with error
        class MockResponse:
            def __init__(self, error):
                self.status_code = 500
                self.content = b'{"error": "Encoding failed"}'
                self._error = error
            
            def json(self):
                return {"error": f"Content encoding failed: {self._error}"}
        
        return MockResponse(str(e))

    payload = {
        "message": commit_message,
        "content": encoded_content,
        "branch": GITHUB_BRANCH
    }

    # If file exists → include SHA
    existing_sha = get_existing_file_sha(path)

    if existing_sha:
        payload["sha"] = existing_sha

    response = requests.put(
        url,
        headers=get_github_headers(),
        json=payload
    )

    return response


# =============================================================================
# Deploy Rule API
# =============================================================================

@csrf_exempt
@require_http_methods(["POST"])
def deploy_rule(request, rule_id):
    """
    Deploy CDS rule to GitHub repository.

    Flow:
    1. Get CDS code from request
    2. Build target file path
    3. Push directly to GitHub API
    4. GitHub auto-creates commit
    5. Update DB status
    """

    try:

        # ---------------------------------------------------------------------
        # Validate Rule
        # ---------------------------------------------------------------------

        try:
            rule = Rule.objects.get(id=rule_id)

        except Rule.DoesNotExist:
            return JsonResponse({
                "status": "error",
                "message": "Rule not found"
            }, status=404)

        # ---------------------------------------------------------------------
        # Parse Request
        # ---------------------------------------------------------------------

        body = json.loads(request.body)

        cds_code = body.get("cdsCode") or rule.cds_code
        cds_baseinfo = body.get("cdsBaseinfo") or rule.cds_baseinfo
        cds_xml = body.get("cdsXml") or rule.cds_xml
        cds_srvd = body.get("cdsSrvd") or rule.cds_srvd
        cds_srvd_srvdsrv = body.get("cdsSrvdSrvdsrv") or rule.cds_srvd_srvdsrv
        cds_srvb = body.get("cdsSrvb") or body.get("cdsSrvbXml") or rule.cds_srvb or rule.cds_srvb_xml
        cds_srvb_xml = body.get("cdsSrvbXml") or body.get("cdsSrvb") or rule.cds_srvb_xml or rule.cds_srvb
        # cds_g4ba = body.get("cdsG4ba") or rule.cds_g4ba
        # Prioritize filenames from request (AI response flow), then DB values.
        cds_code_filename = body.get("cdsCodeFilename") or rule.cds_code_filename
        cds_baseinfo_filename = body.get("cdsBaseinfoFilename") or rule.cds_baseinfo_filename
        cds_xml_filename = body.get("cdsXmlFilename") or rule.cds_xml_filename
        # cds_g4ba_filename = body.get("cdsG4baFilename") or rule.cds_g4ba_filename
        cds_srvd_filename = body.get("cdsSrvdFilename") or rule.cds_srvd_filename
        cds_srvd_srvdsrv_filename = body.get("cdsSrvdSrvdsrvFilename") or rule.cds_srvd_srvdsrv_filename
        cds_srvb_filename = body.get("cdsSrvbFilename") or rule.cds_srvb_filename

        view_name = body.get("viewName")
        if not view_name:
            if cds_code:
                match = re.search(r"define\s+view(?:\s+entity)?\s+([A-Z0-9_]+)", cds_code, re.IGNORECASE)
                if match:
                    view_name = match.group(1).rstrip("_")

        if not view_name:
            derived_name = rule.name or rule.id
            safe_name = re.sub(r"[^A-Z0-9]", "_", derived_name.upper())
            safe_name = re.sub(r"_+", "_", safe_name).rstrip("_")
            view_name = safe_name[:24] if safe_name else f"ZAI_RULE_{rule_id}"

        module = body.get("module", rule.module or "FI")

        environment = body.get("environment", "QA")

        # Debug logging
        print(
            f"DEBUG: Deploy request - cdsCode: {bool(cds_code)}, "
            f"cdsBaseinfo: {bool(cds_baseinfo)}, cdsXml: {bool(cds_xml)}, "
            # f"cdsG4ba: {bool(cds_g4ba)}, cdsSrvd: {bool(cds_srvd)}, cdsSrvdSrvdsrv: {bool(cds_srvd_srvdsrv)}, cdsSrvb: {bool(cds_srvb)}, "
            f"ruleStoredSrvd: {bool(rule.cds_srvd)}, ruleStoredSrvdSrvdsrv: {bool(rule.cds_srvd_srvdsrv)}, ruleStoredSrvb: {bool(rule.cds_srvb)}"
        )
        if cds_baseinfo:
            print(f"DEBUG: cdsBaseinfo length: {len(cds_baseinfo)}")
        if cds_xml:
            print(f"DEBUG: cdsXml length: {len(cds_xml)}")
        # # if cds_g4ba:
        #     print(f"DEBUG: cdsG4ba length: {len(cds_g4ba)}")
        if cds_srvd:
            print(f"DEBUG: cdsSrvd length: {len(cds_srvd)}")
        if cds_srvd_srvdsrv:
            print(f"DEBUG: cdsSrvdSrvdsrv length: {len(cds_srvd_srvdsrv)}")
        if cds_srvb:
            print(f"DEBUG: cdsSrvb length: {len(cds_srvb)}")

        # Save any service artifacts passed in during deploy so future deploys can reuse them
        # if "cdsG4ba" in body and body.get("cdsG4ba"):
            # rule.cds_g4ba = body["cdsG4ba"]
            #   cds_g4ba = body["cdsG4ba"]
        if "cdsSrvd" in body and body.get("cdsSrvd"):
            rule.cds_srvd = body["cdsSrvd"]
            cds_srvd = body["cdsSrvd"]
        if "cdsSrvdSrvdsrv" in body and body.get("cdsSrvdSrvdsrv"):
            rule.cds_srvd_srvdsrv = body["cdsSrvdSrvdsrv"]
            cds_srvd_srvdsrv = body["cdsSrvdSrvdsrv"]
        if "cdsSrvb" in body and body.get("cdsSrvb"):
            rule.cds_srvb = body["cdsSrvb"]
            rule.cds_srvb_xml = body["cdsSrvb"]
            cds_srvb = body["cdsSrvb"]
            cds_srvb_xml = body["cdsSrvb"]
        if "cdsSrvbXml" in body and body.get("cdsSrvbXml"):
            rule.cds_srvb_xml = body["cdsSrvbXml"]
            cds_srvb_xml = body["cdsSrvbXml"]
            if not cds_srvb:
                cds_srvb = body["cdsSrvbXml"]

        # Save any filenames passed in during deploy so all future deploys reuse
        # exactly the same artifact names that came from AI response.
        if "cdsCodeFilename" in body and body.get("cdsCodeFilename"):
            rule.cds_code_filename = body["cdsCodeFilename"].lower()
            cds_code_filename = rule.cds_code_filename
        if "cdsBaseinfoFilename" in body and body.get("cdsBaseinfoFilename"):
            rule.cds_baseinfo_filename = body["cdsBaseinfoFilename"].lower()
            cds_baseinfo_filename = rule.cds_baseinfo_filename
        if "cdsXmlFilename" in body and body.get("cdsXmlFilename"):
            rule.cds_xml_filename = body["cdsXmlFilename"].lower()
            cds_xml_filename = rule.cds_xml_filename
        # if "cdsG4baFilename" in body and body.get("cdsG4baFilename"):
        #     rule.cds_g4ba_filename = body["cdsG4baFilename"].lower()
        #     cds_g4ba_filename = rule.cds_g4ba_filename
        if "cdsSrvdFilename" in body and body.get("cdsSrvdFilename"):
            rule.cds_srvd_filename = body["cdsSrvdFilename"].lower()
            cds_srvd_filename = rule.cds_srvd_filename
        if "cdsSrvdSrvdsrvFilename" in body and body.get("cdsSrvdSrvdsrvFilename"):
            rule.cds_srvd_srvdsrv_filename = body["cdsSrvdSrvdsrvFilename"].lower()
            cds_srvd_srvdsrv_filename = rule.cds_srvd_srvdsrv_filename
        if "cdsSrvbFilename" in body and body.get("cdsSrvbFilename"):
            rule.cds_srvb_filename = body["cdsSrvbFilename"].lower()
            cds_srvb_filename = rule.cds_srvb_filename

        # ---------------------------------------------------------------------
        # Validations
        # ---------------------------------------------------------------------

        if not cds_code:
            return JsonResponse({
                "status": "error",
                "message": "cdsCode is required"
            }, status=400)

        if not view_name:
            return JsonResponse({
                "status": "error",
                "message": "viewName is required"
            }, status=400)

        if not GITHUB_TOKEN:
            return JsonResponse({
                "status": "error",
                "message": "GITHUB_TOKEN not configured"
            }, status=500)

        # ---------------------------------------------------------------------
        # Build GitHub File Paths
        # ---------------------------------------------------------------------

        service_binding_content = cds_srvb or cds_srvb_xml
        # Prefer stored filenames; fall back to rule_agent naming conventions
        expected = expected_filenames(
            _extract_cds_view_name(cds_code) or view_name
        )
        cds_code_filename = (cds_code_filename or expected["cds_code_filename"]).lower()
        cds_baseinfo_filename = (cds_baseinfo_filename or expected["cds_baseinfo_filename"]).lower()
        cds_xml_filename = (cds_xml_filename or expected["cds_xml_filename"]).lower()
        # cds_g4ba_filename = (cds_g4ba_filename or expected["cds_g4ba_filename"]).lower()
        cds_srvd_filename = (cds_srvd_filename or expected["cds_srvd_filename"]).lower()
        cds_srvd_srvdsrv_filename = (
            cds_srvd_srvdsrv_filename or expected["cds_srvd_srvdsrv_filename"]
        ).lower()
        cds_srvb_filename = (cds_srvb_filename or expected["cds_srvb_filename"]).lower()

        sanity = validate_cds_artifacts(
            cds_code=cds_code,
            cds_baseinfo=cds_baseinfo,
            cds_xml=cds_xml,
            # cds_g4ba=cds_g4ba,
            cds_srvd=cds_srvd,
            cds_srvd_srvdsrv=cds_srvd_srvdsrv,
            cds_srvb=cds_srvb,
            cds_srvb_xml=cds_srvb_xml or service_binding_content,
            cds_code_filename=cds_code_filename,
            cds_baseinfo_filename=cds_baseinfo_filename,
            cds_xml_filename=cds_xml_filename,
            # cds_g4ba_filename=cds_g4ba_filename,
            cds_srvd_filename=cds_srvd_filename,
            cds_srvd_srvdsrv_filename=cds_srvd_srvdsrv_filename,
            cds_srvb_filename=cds_srvb_filename,
            expected_rule_name=None,
            # Legacy rules may still use ZV_* sqlViewName; enforce != DDL + length only
            require_sql_suffix=False,
        )
        if not sanity["ok"]:
            return JsonResponse({
                "status": "error",
                "message": "CDS artifact sanity check failed — deploy aborted",
                "ddlName": sanity.get("ddl_name"),
                "sqlViewName": sanity.get("sql_view_name"),
                "issues": sanity.get("issues", []),
            }, status=400)
        
        files_to_deploy = [
            {
                "path": f"src/{cds_code_filename}",
                "content": cds_code,
                "name": "CDS Code"
            }
        ]
        
        # Add optional files if provided and not empty
        if cds_baseinfo and cds_baseinfo.strip():
            files_to_deploy.append({
                "path": f"src/{cds_baseinfo_filename}",
                "content": cds_baseinfo,
                "name": "Baseinfo"
            })
        
        if cds_xml and cds_xml.strip():
            files_to_deploy.append({
                "path": f"src/{cds_xml_filename}",
                "content": cds_xml,
                "name": "XML Definition"
            })


        if cds_srvd and cds_srvd.strip():
            files_to_deploy.append({
                "path": f"src/{cds_srvd_filename}",
                "content": cds_srvd,
                "name": "Service Definition"
            })

        if cds_srvd_srvdsrv and cds_srvd_srvdsrv.strip():
            files_to_deploy.append({
                "path": f"src/{cds_srvd_srvdsrv_filename}",
                "content": cds_srvd_srvdsrv,
                "name": "Service Definition (srvdsrv)"
            })

        if service_binding_content and service_binding_content.strip():
            files_to_deploy.append({
                "path": f"src/{cds_srvb_filename}",
                "content": service_binding_content,
                "name": "Service Binding"
            })

        # ---------------------------------------------------------------------
        # Commit Message
        # ---------------------------------------------------------------------

        commit_message = (
            f"Deploy CDS Rule: {view_name} [{module}] - {len(files_to_deploy)} files"
        )

        # ---------------------------------------------------------------------
        # Push All Files To GitHub
        # ---------------------------------------------------------------------

        deployed_files = []
        failed_files = []

        for file_info in files_to_deploy:
            try:
                # Validate content can be encoded
                if not isinstance(file_info["content"], str):
                    failed_files.append({
                        "file": file_info["name"],
                        "path": file_info["path"],
                        "error": "Content is not a string"
                    })
                    continue
                
                # Use unique commit message for each file
                file_commit_message = (
                    f"Deploy CDS Rule: {view_name} [{module}] - {file_info['name']} file"
                )
                
                github_response = push_file_to_github(
                    path=file_info["path"],
                    content=file_info["content"],
                    commit_message=file_commit_message
                )

                if github_response.status_code not in [200, 201]:
                    failed_files.append({
                        "file": file_info["name"],
                        "path": file_info["path"],
                        "error": github_response.json() if github_response.content else "No response content",
                        "status_code": github_response.status_code
                    })
                else:
                    github_data = github_response.json()
                    deployed_files.append({
                        "file": file_info["name"],
                        "path": file_info["path"],
                        "fileUrl": github_data.get("content", {}).get("html_url"),
                        "downloadUrl": github_data.get("content", {}).get("download_url"),
                        "commitSha": github_data.get("commit", {}).get("sha"),
                    })
            except Exception as e:
                failed_files.append({
                    "file": file_info["name"],
                    "path": file_info["path"],
                    "error": str(e)
                })

        # If any file failed to deploy
        if failed_files and not deployed_files:
            return JsonResponse({
                "status": "error",
                "message": "GitHub deployment failed for all files",
                "failedFiles": failed_files
            }, status=500)

        # Extract details from first successfully deployed file
        first_file = deployed_files[0] if deployed_files else {}
        commit_sha = first_file.get("commitSha")
        github_file_url = first_file.get("fileUrl")

        # ---------------------------------------------------------------------
        # Update DB
        # ---------------------------------------------------------------------

        rule.status = "DEPLOYED"

        rule.lifecycle = "DEPLOYED"

        rule.deployed_env = environment

        # Optional fields if present in model

        if hasattr(rule, "git_commit_hash"):
            rule.git_commit_hash = commit_sha

        if hasattr(rule, "github_file_url"):
            rule.github_file_url = github_file_url

        rule.save()

        # ---------------------------------------------------------------------
        # Final Response
        # ---------------------------------------------------------------------

        return JsonResponse({
            "status": "success",
            "message": (
                f"Rule deployed successfully to GitHub [{environment}] - "
                f"{len(deployed_files)} file(s) deployed"
            ),
            "data": {
                "ruleId": rule.id,
                "viewName": view_name,
                "module": module,
                "environment": environment,
                "filesDeployed": len(deployed_files),
                "filesAttempted": len(files_to_deploy),
                "files": deployed_files,
                "failedFiles": failed_files if failed_files else None,
                "debug": {
                    "cdsCodeProvided": bool(cds_code),
                    "cdsBaseinfoProvided": bool(cds_baseinfo),
                    "cdsXmlProvided": bool(cds_xml),
                    # "cdsG4baProvided": bool(cds_g4ba),
                    "cdsSrvdProvided": bool(cds_srvd),
                    "cdsSrvdSrvdsrvProvided": bool(cds_srvd_srvdsrv),
                    "cdsSrvbProvided": bool(cds_srvb),
                    "cdsSrvbXmlProvided": bool(cds_srvb_xml),
                    "filesToDeploy": [f["name"] for f in files_to_deploy]
                },

                "github": {
                    "repository": (
                        f"{GITHUB_OWNER}/{GITHUB_REPO}"
                    ),

                    "branch": GITHUB_BRANCH,

                    "commitSha": commit_sha,

                    "deployedFiles": [f["path"] for f in deployed_files]
                }
            }
        })

    except json.JSONDecodeError:

        return JsonResponse({
            "status": "error",
            "message": "Invalid JSON"
        }, status=400)

    except Exception as e:

        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

@csrf_exempt
@require_http_methods(["GET"])
def rule_statistics(request):
    """
    Get statistics about rules
    """
    try:
        total = Rule.objects.count()
        draft = Rule.objects.filter(status='DRAFT').count()
        simulation = Rule.objects.filter(status='SIMULATION').count()
        active = Rule.objects.filter(status='ACTIVE').count()
        deployed = Rule.objects.filter(status='DEPLOYED').count()
        archived = Rule.objects.filter(status='ARCHIVED').count()
        
        by_module = {}
        for module in ['FI', 'CO', 'MM', 'SD', 'HR', 'PM', 'PP']:
            by_module[module] = Rule.objects.filter(module=module).count()
        
        by_risk = {
            'LOW': Rule.objects.filter(risk='LOW').count(),
            'MEDIUM': Rule.objects.filter(risk='MEDIUM').count(),
            'HIGH': Rule.objects.filter(risk='HIGH').count(),
            'CRITICAL': Rule.objects.filter(risk='CRITICAL').count(),
        }
        
        return JsonResponse({
            'status': 'success',
            'data': {
                'total': total,
                'byStatus': {
                    'draft': draft,
                    'simulation': simulation,
                    'active': active,
                    'deployed': deployed,
                    'archived': archived,
                },
                'byModule': by_module,
                'byRisk': by_risk,
            }
        })
    
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def generate_test_data(request):
    """
    Generate synthetic test data + a Markdown walkthrough for a CDS view by
    invoking the LangGraph agent in `sap-ai-agent/generate_test_data_agent/`
    in-process.

    Both `rule_agent` and `generate_test_data_agent` expose a top-level package
    named `agent`, so we snapshot and clear any cached `agent`/`agent.*` entries
    from `sys.modules` around the import to avoid resolving to the wrong sibling
    package.
    """
    try:
        body = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON'}, status=400)

    cds_source = (body.get('cdsSource') or '').strip()
    rule_context = (body.get('ruleContext') or '').strip()

    if not cds_source:
        return JsonResponse(
            {'status': 'error', 'message': 'cdsSource is required'},
            status=400,
        )

    import os
    import sys

    agent_root = os.path.abspath(
        os.path.join(
            os.path.dirname(__file__),
            '..',
            '..',
            'AI-Powered-Smart-Screener',
            # 'agent',
            'generate_test_data_agent',
        )
    )

    if not os.path.isdir(agent_root):
        return JsonResponse(
            {
                'status': 'error',
                'message': f'generate_test_data_agent not found at {agent_root}',
            },
            status=500,
        )

    saved_modules = {
        name: mod
        for name, mod in list(sys.modules.items())
        if name == 'agent' or name.startswith('agent.')
    }
    for name in saved_modules:
        sys.modules.pop(name, None)

    inserted_path = False
    if agent_root not in sys.path:
        sys.path.insert(0, agent_root)
        inserted_path = True

    try:
        from agent.graph import build_graph
        from langchain_core.messages import AIMessage  # noqa: F401  (type ref)

        graph = build_graph()
        state = graph.invoke(
            {
                'messages': [],
                'cds_source': cds_source,
                'rule_context': rule_context,
                'session_ended': False,
            }
        )

        output = ''
        if state.get('messages'):
            last_msg = state['messages'][-1]
            output = getattr(last_msg, 'content', '') or ''

        return JsonResponse({
            'status': 'success',
            'data': {'output': output},
        })

    except Exception as e:
        return JsonResponse(
            {'status': 'error', 'message': str(e)},
            status=500,
        )

    finally:
        # Restore module state so a subsequent call to `rule_agent_api` still
        # resolves to the rule_agent's `agent` package.
        for name in list(sys.modules.keys()):
            if name == 'agent' or name.startswith('agent.'):
                sys.modules.pop(name, None)
        for name, mod in saved_modules.items():
            sys.modules[name] = mod
        if inserted_path:
            try:
                sys.path.remove(agent_root)
            except ValueError:
                pass
