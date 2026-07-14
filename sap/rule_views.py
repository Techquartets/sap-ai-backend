"""
Rule Management API endpoints for CRUD operations on fraud detection rules
"""
import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.core.paginator import Paginator
from django.db.models import Q
from uuid import uuid4
from datetime import datetime

from .models import Rule, RuleSimulation, RuleSchedule, RuleExecution, SecurityUser
from .schedule_service import (
    create_schedule_from_payload,
    update_schedule_from_payload,
    schedule_to_enriched_dict,
    get_schedule_parameter_preview,
)

SCHEDULE_CREATE_ROLES = {'Admin', 'Analyst'}


def _request_user_role(request):
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return None
    try:
        return SecurityUser.objects.get(user=request.user).role
    except SecurityUser.DoesNotExist:
        return None


def _user_can_create_schedule(request):
    role = _request_user_role(request)
    if role is None:
        return True
    return role in SCHEDULE_CREATE_ROLES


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
            
            # Create rule
            rule = Rule.objects.create(
                id=rule_id,
                name=body.get('name', ''),
                description=body.get('description', ''),
                status=body.get('status', 'DRAFT'),
                lifecycle=body.get('lifecycle', 'DRAFT'),
                module=body.get('module', 'FI'),
                risk=body.get('risk', 'MEDIUM'),
                version=body.get('version', '1.0.0'),
                origin=body.get('origin', 'API'),
                thresholds=body.get('thresholds', {}),
                dynamic_parameters=body.get('dynamicParameters', {}),
                cds_code=body.get('cdsCode', ''),
                cds_baseinfo=body.get('cdsBaseinfo', ''),
                cds_xml=body.get('cdsXml', ''),
                cds_srvd=body.get('cdsSrvd', ''),
                cds_srvb=body.get('cdsSrvb', ''),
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
            if 'cdsSrvd' in body:
                rule.cds_srvd = body['cdsSrvd']
            if 'cdsSrvb' in body:
                rule.cds_srvb = body['cdsSrvb']
            if 'deployedEnv' in body:
                rule.deployed_env = body['deployedEnv']
            if 'activatedAt' in body and body['activatedAt']:
                rule.activated_at = datetime.fromisoformat(body['activatedAt'].replace('Z', '+00:00'))
            if 'dynamicParameters' in body:
                rule.dynamic_parameters = body['dynamicParameters']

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


def _parse_sim_date(value):
    if not value:
        return None
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()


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
        dynamic_params = body.get('dynamic_params') or body.get('dynamicParams') or {}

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
            date_from=_parse_sim_date(body.get('dateFrom') or body.get('fromDate')),
            date_to=_parse_sim_date(body.get('dateTo') or body.get('toDate')),
            dynamic_params=dynamic_params,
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

        cds_code = body.get("cdsCode")
        cds_baseinfo = body.get("cdsBaseinfo")
        cds_xml = body.get("cdsXml")
        cds_srvd = body.get("cdsSrvd")
        cds_srvb = body.get("cdsSrvb")

        view_name = body.get("viewName")

        module = body.get("module", rule.module or "FI")

        environment = body.get("environment", "QA")

        # Debug logging
        print(f"DEBUG: Deploy request - cdsCode: {bool(cds_code)}, cdsBaseinfo: {bool(cds_baseinfo)}, cdsXml: {bool(cds_xml)}")
        if cds_baseinfo:
            print(f"DEBUG: cdsBaseinfo length: {len(cds_baseinfo)}")
        if cds_xml:
            print(f"DEBUG: cdsXml length: {len(cds_xml)}")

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

        base_path = f"src/{view_name.lower()}"
        
        files_to_deploy = [
            {
                "path": f"{base_path}.ddls.asddls",
                "content": cds_code,
                "name": "CDS Code"
            }
        ]
        
        # Add optional files if provided and not empty
        if cds_baseinfo and cds_baseinfo.strip():
            files_to_deploy.append({
                "path": f"{base_path}.ddls.baseinfo",
                "content": cds_baseinfo,
                "name": "Baseinfo"
            })
        
        if cds_xml and cds_xml.strip():
            files_to_deploy.append({
                "path": f"{base_path}.ddls.xml",
                "content": cds_xml,
                "name": "XML Definition"
            })

        if cds_srvd and cds_srvd.strip():
            files_to_deploy.append({
                "path": "src/ZAI_SERVICE.srvd.srvd",
                "content": cds_srvd,
                "name": "Service Definition"
            })

        if cds_srvb and cds_srvb.strip():
            files_to_deploy.append({
                "path": "src/ZAI_SERV_BINDING.srvb.srvb",
                "content": cds_srvb,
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
def create_rule_schedule(request):
    """
    Create a one-time or recurring schedule for rule actions.
    APScheduler processes due schedules every 60s when the Django server is running.
    """
    try:
        if not _user_can_create_schedule(request):
            return JsonResponse({
                'status': 'error',
                'message': 'Your role is not permitted to create schedules',
            }, status=403)
        body = json.loads(request.body)
        schedule = create_schedule_from_payload(body)
        return JsonResponse({
            'status': 'success',
            'message': 'Schedule created successfully',
            'data': schedule_to_enriched_dict(schedule),
        }, status=201)
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON'}, status=400)
    except ValueError as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

@csrf_exempt
@require_http_methods(["GET"])
def schedule_parameter_preview(request):
    """Return CDS view parameters pre-filled from live simulation for schedule creation."""
    try:
        if not _user_can_create_schedule(request):
            return JsonResponse({
                'status': 'error',
                'message': 'Your role is not permitted to create schedules',
            }, status=403)

        rule_ids_raw = (request.GET.get('ruleIds') or request.GET.get('rule_ids') or '').strip()
        environment = (request.GET.get('environment') or '').strip()
        rule_ids = [rid.strip() for rid in rule_ids_raw.split(',') if rid.strip()]

        if not rule_ids:
            return JsonResponse({'status': 'error', 'message': 'At least one rule is required'}, status=400)
        if not environment:
            return JsonResponse({'status': 'error', 'message': 'Target environment is required'}, status=400)

        preview = get_schedule_parameter_preview(rule_ids, environment)
        return JsonResponse({
            'status': 'success',
            'data': preview,
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

@csrf_exempt
@require_http_methods(["GET"])
def list_rule_schedules(request):
    """List rule schedules with optional filters."""
    try:
        qs = RuleSchedule.objects.all().order_by('-created_at')

        active_only = request.GET.get('active', 'true').lower() != 'false'
        archived_only = request.GET.get('archived', '').lower() == 'true'
        if archived_only:
            qs = qs.filter(is_archived=True)
        elif active_only:
            qs = qs.filter(is_active=True, is_archived=False)
        else:
            qs = qs.filter(is_archived=False).exclude(
                schedule_type='ONE_TIME',
                is_active=False,
            )

        environment = (request.GET.get('environment') or '').strip()
        if environment:
            qs = qs.filter(environment__iexact=environment)

        schedule_type = (request.GET.get('type') or '').strip()
        if schedule_type:
            qs = qs.filter(schedule_type=schedule_type)

        frequency = (request.GET.get('frequency') or '').strip()
        if frequency:
            if frequency == 'ONE_TIME':
                qs = qs.filter(schedule_type='ONE_TIME')
            else:
                qs = qs.filter(frequency=frequency)

        search = (request.GET.get('search') or '').strip()
        if search:
            rule_ids = list(
                Rule.objects.filter(
                    Q(name__icontains=search) | Q(id__icontains=search)
                ).values_list('id', flat=True)
            )
            search_q = (
                Q(id__icontains=search)
                | Q(name__icontains=search)
                | Q(environment__icontains=search)
            )
            for rid in rule_ids:
                search_q |= Q(rule_ids__icontains=rid)
            qs = qs.filter(search_q)

        return JsonResponse({
            'status': 'success',
            'data': [schedule_to_enriched_dict(s) for s in qs],
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["PATCH", "PUT"])
def update_rule_schedule(request, schedule_id):
    """Update schedule frequency / execution time (admin use)."""
    try:
        schedule = RuleSchedule.objects.get(id=schedule_id)
        body = json.loads(request.body)
        updated = update_schedule_from_payload(schedule, body)
        if body.get('archive'):
            message = 'Schedule archived successfully'
        elif 'isActive' in body and body.get('isActive') is False:
            message = 'Schedule deactivated successfully'
        elif 'isActive' in body and body.get('isActive') is True:
            message = 'Schedule activated successfully'
        else:
            message = 'Schedule updated successfully'
        return JsonResponse({
            'status': 'success',
            'message': message,
            'data': schedule_to_enriched_dict(updated),
        })
    except RuleSchedule.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Schedule not found'}, status=404)
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON'}, status=400)
    except ValueError as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["GET"])
def list_schedule_executions(request):
    """List scheduled rule execution history."""
    try:
        qs = RuleExecution.objects.select_related('rule', 'schedule').filter(
            schedule__isnull=False
        )

        environment = (request.GET.get('environment') or '').strip()
        if environment:
            qs = qs.filter(environment__iexact=environment)

        status = (request.GET.get('status') or '').strip()
        if status:
            qs = qs.filter(status=status.upper())

        schedule_id = (request.GET.get('scheduleId') or '').strip()
        if schedule_id:
            qs = qs.filter(schedule_id=schedule_id)

        rule_id = (request.GET.get('ruleId') or '').strip()
        if rule_id:
            qs = qs.filter(rule_id=rule_id)

        search = (request.GET.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(rule__name__icontains=search)
                | Q(rule__id__icontains=search)
                | Q(schedule__id__icontains=search)
                | Q(schedule__name__icontains=search)
                | Q(case_ids__icontains=search)
            )

        from_date = (request.GET.get('fromDate') or '').strip()
        to_date = (request.GET.get('toDate') or '').strip()
        if from_date:
            qs = qs.filter(executed_at__date__gte=from_date[:10])
        if to_date:
            qs = qs.filter(executed_at__date__lte=to_date[:10])

        limit = min(int(request.GET.get('limit', 100)), 500)
        qs = qs.order_by('-executed_at')[:limit]

        return JsonResponse({
            'status': 'success',
            'data': [execution.to_dict() for execution in qs],
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["DELETE"])
def delete_schedule_execution(request, execution_id):
    """Delete a single scheduled rule execution history record."""
    try:
        execution = RuleExecution.objects.get(id=execution_id, schedule__isnull=False)
        execution.delete()
        return JsonResponse({
            'status': 'success',
            'message': 'Execution record deleted',
        })
    except RuleExecution.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Execution not found'}, status=404)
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
            'sap-ai-agent',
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

    from sap.models import LLMSettings

    llm_settings = LLMSettings.get_settings()
    if not llm_settings.llm_enabled:
        return JsonResponse(
            {
                'status': 'error',
                'message': 'LLM usage is currently disabled by an administrator.',
            },
            status=503,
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

    from sap.services.llm.runtime_config import (
        LLMConfigError,
        prepare_llm_invocation_context,
        reset_llm_invocation_context,
    )
    from sap.views import _get_request_security_user

    try:
        context_token = prepare_llm_invocation_context(
            user=_get_request_security_user(request),
            llm_settings=llm_settings,
            agent_name="generate_test_data_agent",
        )
    except LLMConfigError as exc:
        return JsonResponse({"status": "error", "message": str(exc)}, status=503)

    try:
        from agent.graph import build_graph
        from langchain_core.messages import AIMessage  # noqa: F401  (type ref)

        graph = build_graph()
        try:
            state = graph.invoke(
                {
                    'messages': [],
                    'cds_source': cds_source,
                    'rule_context': rule_context,
                    'session_ended': False,
                }
            )
        finally:
            reset_llm_invocation_context(context_token)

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
