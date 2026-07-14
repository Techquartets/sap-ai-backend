import os
import re
import sys
from dotenv import load_dotenv
from datetime import datetime

# Load .env FIRST before any imports that use it
load_dotenv()

from django.conf import settings
from django.http import JsonResponse, StreamingHttpResponse
from .services.sap_client import SAPClient
from .services.realtime_monitor import get_monitor
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.utils import timezone
from .models import DetectedAnomaly, Rule, RuleSimulation
import json
import time
from langchain_core.messages import HumanMessage
from datetime import timedelta

from django.contrib.auth.models import User
from django.contrib.auth import authenticate, login as django_login
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from .models import Notification, SecurityUser, FailedLoginAttempt
from django.contrib.auth.decorators import login_required
from django.contrib.auth import logout


CHAT_STATES = {}


def get_field(record, possible_fields, default=None):
    """
    Try multiple possible SAP field names dynamically.
    """
    for field in possible_fields:
        value = record.get(field)

        if value not in [None, ""]:
            return value

    return default

def extract_code_block(text, language):
    """
    Extract code block from markdown by language identifier.
    More robust version that handles various formats.
    E.g., extract_code_block(text, 'json') -> returns content between ```json and ```
    Returns None if not found.
    """
    if not text:
        return None
    
    # More robust pattern that captures everything between ```language and the next ```
    pattern = rf"```{language}[\s\S]*?```"
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        content = match.group(0)
        # Remove the opening ```language
        content = re.sub(rf"```{language}", "", content, flags=re.IGNORECASE)
        # Remove the closing ```
        content = re.sub(r"```$", "", content)
        return content.strip()
    return None


def parse_ai_response_artifacts(ai_reply):
    """
    Parse the AI response to extract structured artifacts:
    - cdsCode: ABAP CDS view code (between ```abap)
    - cdsBaseinfo: JSON baseinfo (between ```json)
    - cdsXml: XML definition (between ```xml)
    
    Returns dict with extracted artifacts.
    """
    artifacts = {
        "cdsCode": extract_code_block(ai_reply, "abap"),
        "cdsBaseinfo": extract_code_block(ai_reply, "json"),
        "cdsXml": extract_code_block(ai_reply, "xml"),
    }
    print("DEBUG: Extracted artifacts:", artifacts)  # Debug log
    return artifacts


def extract_dynamic_parameters_from_cds(cds_code):
    """
    Extract CDS parameters directly from ABAP CDS source.

    Example:
        with parameters
            p_posting_date_from : abap.dats,
            p_amount_threshold  : abap.dec(15,2)

    Returns:
    {
        "VIEW": "ZC_DuplicateVendorInvoice",
        "LIST": [
            {
                "name": "p_posting_date_from",
                "type": "abap.dats",
                "label": "Posting Date From"
            }
        ]
    }
    """

    if not cds_code:
        return None

    try:
        # Extract view name
        view_match = re.search(
            r"define\s+view\s+entity\s+(\w+)",
            cds_code,
            re.IGNORECASE
        )

        view_name = view_match.group(1) if view_match else None

        # Extract parameter block
        param_block_match = re.search(
            r"with\s+parameters(.*?)as\s+select",
            cds_code,
            re.IGNORECASE | re.DOTALL
        )

        if not param_block_match:
            return None

        param_block = param_block_match.group(1)

        # Extract individual params
        param_pattern = re.compile(
            r"""
            @EndUserText\.label:\s*'(?P<label>[^']+)'
            \s*
            (?P<name>\w+)\s*:\s*(?P<type>[^\n,]+)
            """,
            re.VERBOSE | re.IGNORECASE
        )

        params = []

        for match in param_pattern.finditer(param_block):
            params.append({
                "name": match.group("name").strip(),
                "type": match.group("type").strip(),
                "label": match.group("label").strip(),
            })

        return {
            "VIEW": view_name,
            "LIST": params
        }

    except Exception as e:
        print("ERROR extracting CDS parameters:", str(e))
        return None

def _rule_agent_root_path():
    if hasattr(settings, 'AGENT_PATH') and settings.AGENT_PATH:
        return os.path.abspath(os.fspath(settings.AGENT_PATH))
    workspace_root = os.path.dirname(settings.BASE_DIR)
    return os.path.abspath(
        os.path.join(workspace_root, 'sap-ai-agent', 'rule_agent')
    )


def _ensure_rule_agent_path():
    agent_path = _rule_agent_root_path()

    if agent_path and os.path.isdir(agent_path):
        if agent_path not in sys.path:
            sys.path.insert(0, agent_path)
        return True

    return False


def _initial_rule_agent_state():
    return {
        "messages": [],
        "cds_flow_started": False,
        "intent": None,
        "required_fields": None,
        "collected_fields": {},
        "missing_fields": [],
        "explained": False,
        "approved": False,
        "cds_delivered": False,
        "cds_review_done": False,
        "session_ended": False,
        "cds_code": None,
        "summary_human_count": 0,
        "cds_syntax_status": None,
        "cds_syntax_issues": [],
        "cds_syntax_retries": 0,
        "cds_syntax_review_done": False,
        "params_phase": None,
        "cds_parameter_inputs": {},
        "cds_parameters": [],
        "parameters_collection_done": False,
        "reference_examples_text": None,
        "reference_examples_meta": [],
    }


def _reload_rule_agent_modules():
    if not _ensure_rule_agent_path():
        raise RuntimeError(f"Rule agent path not found")
    modules_to_reload = [key for key in list(sys.modules.keys()) if 'rule_agent' in key.lower() or key.startswith('agent')]
    for module_name in modules_to_reload:
        sys.modules.pop(module_name, None)



def test_sap_connection(request):
    client = SAPClient()

    try:
        result = client.check_connection()
        status_code = 200 if result["status"] == "connected" else 503
        return JsonResponse(result, status=status_code)
    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


@csrf_exempt
@require_http_methods(["GET"])
def realtime_sap_stream(request):
    """
    Server-Sent Events (SSE) endpoint for real-time SAP data streaming
    """
    def event_stream():
        monitor = get_monitor()
        
        if not monitor.is_running:
            monitor.start()

        # Send initial data
        current_data = monitor.get_current_data()
        if current_data:
            yield f"data: {json.dumps(current_data)}\n\n"

        # Keep connection open and send updates
        last_data = current_data
        try:
            while True:
                time.sleep(1)
                new_data = monitor.get_current_data()
                
                if new_data and new_data != last_data:
                    yield f"data: {json.dumps(new_data)}\n\n"
                    last_data = new_data
        except GeneratorExit:
            pass

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response['Cache-Control'] = 'no-cache'
    response['X-Accel-Buffering'] = 'no'
    return response


@csrf_exempt
@require_http_methods(["GET"])
def sap_realtime_data(request):
    """
    Get current SAP real-time data
    """
    try:
        monitor = get_monitor()
        
        if not monitor.is_running:
            monitor.start()

        current_data = monitor.get_current_data()
        
        if not current_data:
            # If no data yet, make a direct call
            client = SAPClient()
            current_data = {
                "status": "connected",
                "badge": client.get_badge_number(),
                "notifications": client.get_notifications()
            }

        return JsonResponse({
            "status": "success",
            "data": current_data,
            "connection_status": monitor.get_connection_status()
        })
    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def start_realtime_monitoring(request):
    """
    Start real-time SAP monitoring
    """
    try:
        body = json.loads(request.body)
        poll_interval = body.get('poll_interval', 5)
        
        monitor = get_monitor(poll_interval)
        monitor.start()
        
        return JsonResponse({
            "status": "success",
            "message": "Real-time monitoring started",
            "poll_interval": poll_interval
        })
    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def stop_realtime_monitoring(request):
    """
    Stop real-time SAP monitoring
    """
    try:
        monitor = get_monitor()
        monitor.stop()
        
        return JsonResponse({
            "status": "success",
            "message": "Real-time monitoring stopped"
        })
    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)
def sap_api(request):
    """
    Generic SAP API endpoint for AI Agent integration
    """
    client = SAPClient()

    try:
        # Get endpoint from query parameter or request body
        if request.method == "GET":
            endpoint = request.GET.get('endpoint')
            params = request.GET.dict()
            params.pop('endpoint', None)  # Remove endpoint from params
        else:  # POST
            body = json.loads(request.body)
            endpoint = body.get('endpoint')
            params = body.get('params', {})

        if not endpoint:
            return JsonResponse({
                "status": "error",
                "message": "endpoint parameter is required"
            }, status=400)

        if request.method == "GET":
            data = client.get(endpoint, params)
        else:
            data = client.post(endpoint, params)

        return JsonResponse({
            "status": "success",
            "sap_response": data
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def rule_agent_api(request):

    try:
        body = json.loads(request.body)

        user_input = body.get("message")
        session_id = body.get("sessionId")

        if not user_input:
            return JsonResponse({
                "status": "error",
                "message": "message is required"
            }, status=400)

        if not session_id:
            session_id = "default"

        agent_root = _rule_agent_root_path()
        if not os.path.isdir(agent_root):
            return JsonResponse({
                "status": "error",
                "message": f"rule_agent not found at {agent_root}",
            }, status=500)

        from sap.models import LLMSettings

        llm_settings = LLMSettings.get_settings()
        if not llm_settings.llm_enabled:
            return JsonResponse({
                "status": "error",
                "message": "LLM usage is currently disabled by an administrator.",
            }, status=503)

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

        try:
            context_token = prepare_llm_invocation_context(
                user=_get_request_security_user(request),
                llm_settings=llm_settings,
                agent_name="rule_agent",
            )
        except LLMConfigError as exc:
            return JsonResponse({"status": "error", "message": str(exc)}, status=503)

        try:
            from agent.graph import build_graph

            graph = build_graph()

            # Restore previous state
            state = CHAT_STATES.get(session_id)

            # First conversation
            if not state:
                state = _initial_rule_agent_state()

            try:
                # Invoke graph with previous state
                messages = list(state.get("messages", [])) + [HumanMessage(content=user_input)]
                state = graph.invoke({
                    **state,
                    "messages": messages
                })
            finally:
                reset_llm_invocation_context(context_token)

            # Save updated state
            CHAT_STATES[session_id] = state

            # Extract latest AI message
            ai_reply = ""

            if state.get("messages"):
                last_msg = state["messages"][-1]
                ai_reply = getattr(last_msg, "content", "")

            # Parse artifacts from AI response (cdsCode, cdsBaseinfo, cdsXml, dynamicParameters)
            artifacts = parse_ai_response_artifacts(ai_reply)
            dynamic_parameters = extract_dynamic_parameters_from_cds(artifacts.get("cdsCode"))

            # Debug logging
            print(f"DEBUG: Artifacts extracted - cdsCode: {bool(artifacts.get('cdsCode'))}, cdsBaseinfo: {bool(artifacts.get('cdsBaseinfo'))}, cdsXml: {bool(artifacts.get('cdsXml'))}")
            if artifacts.get('cdsBaseinfo'):
                print(f"DEBUG: cdsBaseinfo length: {len(artifacts['cdsBaseinfo'])}")
            if artifacts.get('cdsXml'):
                print(f"DEBUG: cdsXml length: {len(artifacts['cdsXml'])}")
            if dynamic_parameters:
                print(f"DEBUG: Found dynamic_parameters with {len(dynamic_parameters.get('LIST', []))} parameters")

            collected = state.get("collected_fields", {})
            print("DEBUG dynamic_parameters =", json.dumps(dynamic_parameters, indent=2))

            response_data = {
                "status": "success",
                "reply": ai_reply,
                "type": "rule_result" if state.get("cds_code") else "info",
                "module": collected.get("module", "FI"),
                "riskScore": collected.get("risk_score", 75),
                "cdsCode": artifacts.get("cdsCode") or state.get("cds_code"),
                "cdsBaseinfo": artifacts.get("cdsBaseinfo") or state.get("cds_baseinfo"),
                "cdsXml": artifacts.get("cdsXml") or state.get("cds_xml"),
                "cdsSrvd": state.get("cds_srvd_text"),
                "cdsSrvb": state.get("cds_srvb_text"),
                "dynamicParameters": dynamic_parameters,
                "threshold": collected.get("amount_threshold", 50000),
                "timeDiff": collected.get("days_difference", 7),
            }

            if state.get("session_ended") or state.get("cds_delivered"):
                CHAT_STATES.pop(session_id, None)

            return JsonResponse(response_data)

        finally:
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

    except Exception as e:
        import traceback

        return JsonResponse({
            "status": "error",
            "message": str(e),
            "trace": traceback.format_exc()
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def apply_rule_to_sap(request):
    """
    Apply the generated fraud detection rule to SAP system
    Takes the CDS code and applies it to SAP
    """
    try:
        body = json.loads(request.body)
        cds_code = body.get('cds_code')
        rule_name = body.get('rule_name', 'FraudDetectionRule')

        if not cds_code:
            return JsonResponse({
                "status": "error",
                "message": "cds_code parameter is required"
            }, status=400)

        client = SAPClient()

        # SAP endpoint to create/deploy a rule (adjust based on your SAP system)
        # This typically would be an OData endpoint for rule management
        endpoint = f"/sap/opu/odata4/iwngw/fraud_rules/default/fraud_rules_srv/0001/Rules"
        
        payload = {
            "RuleName": rule_name,
            "RuleDefinition": cds_code,
            "Status": "ACTIVE",
            "CreatedDate": time.strftime('%Y-%m-%dT%H:%M:%SZ')
        }

        result = client.post(endpoint, payload)

        return JsonResponse({
            "status": "success",
            "message": f"Rule '{rule_name}' applied to SAP successfully",
            "rule_id": result.get("RuleID"),
            "sap_response": result
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": f"Failed to apply rule to SAP: {str(e)}"
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def execute_rule_on_sap_data(request):
    """
    Execute the fraud detection rule on SAP data
    Query SAP with the applied rule and get filtered results
    """
    try:
        body = json.loads(request.body)
        rule_id = body.get('rule_id')
        entity_type = body.get('entity_type', 'Transactions')  # What to scan
        filters = body.get('filters', {})

        if not rule_id:
            return JsonResponse({
                "status": "error",
                "message": "rule_id parameter is required"
            }, status=400)

        client = SAPClient()

        # Query SAP for data matching the rule
        endpoint = f"/sap/opu/odata4/iwngw/analytics/default/analytics_srv/0001/{entity_type}"
        
        query_params = {
            "RuleID": rule_id,
            "$filter": "IsFraud eq true",  # Filter by fraud detection rule
            "$select": "TransactionID,Amount,Timestamp,CustomerID,Location,IsFraud"
        }
        
        # Add custom filters if provided
        if filters:
            for key, value in filters.items():
                query_params[key] = value

        result = client.get(endpoint, query_params)

        return JsonResponse({
            "status": "success",
            "message": f"Rule executed on SAP data",
            "rule_id": rule_id,
            "suspicious_transactions": result.get("d", {}).get("results", []),
            "transaction_count": len(result.get("d", {}).get("results", []))
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": f"Failed to execute rule on SAP data: {str(e)}"
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def complete_fraud_detection_flow(request):
    """
    Complete end-to-end flow:
    1. Generate rule from user input
    2. Apply rule to SAP
    3. Execute rule on SAP data
    4. Return results
    """
    try:
        body = json.loads(request.body)
        user_input = body.get('user_input')

        if not user_input:
            return JsonResponse({
                "status": "error",
                "message": "user_input parameter is required"
            }, status=400)

        # Step 1: Generate fraud detection rule using AI Agent
        from sap.models import LLMSettings
        from sap.services.llm.runtime_config import (
            LLMConfigError,
            prepare_llm_invocation_context,
            reset_llm_invocation_context,
        )

        llm_settings = LLMSettings.get_settings()
        if not llm_settings.llm_enabled:
            return JsonResponse({
                "status": "error",
                "message": "LLM usage is currently disabled by an administrator.",
            }, status=503)

        try:
            context_token = prepare_llm_invocation_context(
                user=_get_request_security_user(request),
                llm_settings=llm_settings,
                agent_name="rule_agent",
            )
        except LLMConfigError as exc:
            return JsonResponse({"status": "error", "message": str(exc)}, status=503)

        try:
            _reload_rule_agent_modules()
            from agent.graph import process_rule_request

            rule_result = process_rule_request(user_input)
        finally:
            reset_llm_invocation_context(context_token)

        if rule_result.get("status") == "error":
            return JsonResponse(rule_result, status=500)

        cds_code = rule_result.get("cds_code")
        rule_name = rule_result.get("intent", "FraudRule")

        # Step 2: Apply rule to SAP
        client = SAPClient()
        
        try:
            endpoint = "/sap/opu/odata4/iwngw/fraud_rules/default/fraud_rules_srv/0001/Rules"
            payload = {
                "RuleName": rule_name,
                "RuleDefinition": cds_code,
                "Status": "ACTIVE"
            }
            sap_rule_response = client.post(endpoint, payload)
            rule_id = sap_rule_response.get("RuleID", "RULE_001")
        except Exception as e:
            rule_id = "RULE_FALLBACK"
            sap_rule_response = {"error": str(e)}

        # Step 3: Execute rule on SAP data
        try:
            endpoint = "/sap/opu/odata4/iwngw/analytics/default/analytics_srv/0001/Transactions"
            query_params = {
                "RuleID": rule_id,
                "$filter": "IsFraud eq true",
                "$select": "TransactionID,Amount,Timestamp,CustomerID,Location"
            }
            sap_query_result = client.get(endpoint, query_params)
            transactions = sap_query_result.get("d", {}).get("results", [])
        except Exception as e:
            transactions = []
            sap_query_result = {"error": str(e)}

        # Step 4: Return complete response
        return JsonResponse({
            "status": "success",
            "message": "Complete fraud detection flow executed",
            "workflow": {
                "step_1_rule_generation": {
                    "intent": rule_result.get("intent"),
                    "generated_cds_code": cds_code[:200] + "..." if cds_code else None,
                    "approved": rule_result.get("approved")
                },
                "step_2_apply_to_sap": {
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "sap_response": sap_rule_response
                },
                "step_3_execute_on_data": {
                    "transactions_found": len(transactions),
                    "transactions": transactions[:10]  # Show first 10
                },
                "step_4_summary": {
                    "total_suspicious": len(transactions),
                    "rule_status": "ACTIVE"
                }
            }
        })

    except Exception as e:
        import traceback
        return JsonResponse({
            "status": "error",
            "message": str(e),
            "trace": traceback.format_exc()[:500]
        }, status=500)


def parse_sap_date(date_str):
    """Convert SAP /Date(XXXXXXXXXX)/ to timezone-aware Python datetime (UTC)."""
    if not date_str:
        return None
    match = re.search(r'\d+', date_str)
    if match:
        timestamp = int(match.group()) / 1000
        return datetime.fromtimestamp(timestamp, tz=timezone.UTC)
    return None


@csrf_exempt
@require_http_methods(["GET"])
def get_detected_anomalies(request):
    """
    Dynamic SAP OData anomaly ingestion endpoint.

    Features:
    - Dynamically detects SAP fields
    - Works across multiple CDS views
    - Stores anomalies in DB
    - Handles duplicate invoice CDS generically
    """

    import requests
    import traceback

    try:

        # --------------------------------------------------
        # Helpers
        # --------------------------------------------------

        def get_field(record, possible_fields, default=None):
            """
            Return first matching field value from SAP record.
            """
            for field in possible_fields:
                value = record.get(field)

                if value not in [None, "", "null"]:
                    return value

            return default
        def build_dynamic_sap_params(request_params):
            """
            Build SAP CDS parameter string dynamically.

            Handles:
            - date
            - datetime
            - numeric
            - string
            """

            from datetime import datetime

            sap_parts = []

            ignored_keys = [
                'limit',
                'rule_id',
                'sim_id',
                'persist',
                '$format',
                '$top'
            ]

            for key, value in request_params.items():

                if key in ignored_keys:
                    continue

                if value is None or value == "":
                    continue

                value = str(value).strip()

                # -----------------------------------
                # DATE FORMAT (2026-01-01)
                # Convert to SAP datetime
                # -----------------------------------

                try:
                    parsed_date = datetime.strptime(value, "%Y-%m-%d")

                    sap_datetime = parsed_date.strftime(
                        "%Y-%m-%dT00:00:00"
                    )

                    sap_parts.append(
                        f"{key}=datetime'{sap_datetime}'"
                    )

                    continue

                except:
                    pass

                # -----------------------------------
                # DATETIME FORMAT
                # -----------------------------------

                if "T" in value and ":" in value:

                    sap_parts.append(
                        f"{key}=datetime'{value}'"
                    )

                # -----------------------------------
                # NUMERIC
                # -----------------------------------

                elif value.replace(".", "", 1).isdigit():

                    sap_parts.append(
                        f"{key}={value}"
                    )

                # -----------------------------------
                # STRING
                # -----------------------------------

                else:

                    sap_parts.append(
                        f"{key}='{value}'"
                    )

            return ",".join(sap_parts)
        def safe_float(value, default=0):
            try:
                return float(value)
            except:
                return default

        # --------------------------------------------------
        # Query Params
        # --------------------------------------------------

        rule_id = request.GET.get('rule_id', '').strip() or None
        sim_id = request.GET.get('sim_id', '').strip() or None

        # When persist=1/true, detected anomalies are stored in the
        # DetectedAnomaly table (used by the scheduling flow). Default off so the
        # live-view flow stays storage-free.
        persist = request.GET.get('persist', '').strip().lower() in ('1', 'true', 'yes')

        try:
            limit = int(request.GET.get('limit', 100))
            limit = min(max(limit, 1), 1000)
        except:
            limit = 100

        # --------------------------------------------------
        # SAP Client
        # --------------------------------------------------

        client = SAPClient()

    
        dyn_param = build_dynamic_sap_params(request.GET)
        ODATA_ENDPOINT = (
            "/sap/opu/odata/sap/ZAI_DUPL_INV1_CDS/"
            f"ZAI_DUPL_INV1({dyn_param})"
            "/Set"
        )
        # Dynamic CDS endpoint
        # ODATA_ENDPOINT = (
        #     "/sap/opu/odata/sap/ZAI_DUPL_INV1_CDS/"
        #     "ZAI_DUPL_INV1("
        #     "p_budat_from=datetime'2025-01-01T00:00:00',"
        #     "p_budat_to=datetime'2026-05-15T00:00:00'"
        #     ")"
        # )

        odata_params = {
            '$format': 'json',
            '$top': limit
        }

        # --------------------------------------------------
        # Fetch SAP Data
        # --------------------------------------------------

        odata_results = client.get(
            ODATA_ENDPOINT,
            params=odata_params
        )

        odata_records = odata_results.get('d', {}).get('results', [])

        # --------------------------------------------------
        # Stats
        # --------------------------------------------------

        created_count = 0
        updated_count = 0
        skipped_count = 0
        error_count = 0

        anomalies_data = []
        debug_info = []

        # --------------------------------------------------
        # Optional Relations (only needed when persisting)
        # --------------------------------------------------

        rule = None
        simulation = None

        if persist:
            if rule_id:
                rule = Rule.objects.filter(id=rule_id).first()
            if sim_id:
                simulation = RuleSimulation.objects.filter(sim_id=sim_id).first()

        # --------------------------------------------------
        # Process SAP Records
        # --------------------------------------------------

        for index, record in enumerate(odata_records):

            try:

                # ------------------------------------------
                # Dynamic Invoice Detection
                # ------------------------------------------

                original_invoice = get_field(record, [
                    'OriginalInvoiceDoc',
                    'InvoiceDocNumber',
                    'AccountingDocument',
                    'DocumentNumber',
                    'InvoiceNumber'
                ])

                # Dynamic duplicate detection
                duplicate_invoice = get_field(record, [
                    'DuplicateInvoiceDoc',
                    'DuplicateDocument',
                    'ReferenceInvoice'
                ])

                duplicate_count = int(
                    get_field(record, [
                        'DuplicateCount',
                        'DuplicateInvoices'
                    ], 0)
                )

                # Synthesize duplicate doc when OData omits it (common for
                # ZAI_DUPL_INV1 — rows are duplicate hits via self-join)
                if not duplicate_invoice and original_invoice:
                    duplicate_invoice = f"{original_invoice}-DUP"

                if not original_invoice:
                    skipped_count += 1
                    debug_info.append(
                        f"Skipped record {index}: Invoice not found"
                    )
                    continue

                # ------------------------------------------
                # Dynamic Vendor
                # ------------------------------------------

                vendor = get_field(record, [
                    'Vendor',
                    'VendorCode',
                    'Supplier',
                    'BusinessPartner'
                ], '')

                vendor_name = get_field(record, [
                    'VendorName',
                    'SupplierName',
                    'BusinessPartnerName'
                ], 'Unknown')

                # ------------------------------------------
                # Dynamic Amount
                # ------------------------------------------

                amount = safe_float(
                    get_field(record, [
                        'Amount',
                        'InvoiceAmount',
                        'DocumentAmount',
                        'NetAmount'
                    ], 0)
                )

                currency = get_field(record, [
                    'Currency',
                    'DocumentCurrency'
                ], 'INR')

                # ------------------------------------------
                # Dynamic Dates
                # ------------------------------------------

                document_date = get_field(record, [
                    'OriginalDocumentDate',
                    'DocumentDate',
                    'PostingDate',
                    'InvoiceCreationDate'
                ])

                detected_at = (
                    parse_sap_date(document_date)
                    or timezone.now()
                )

                # ------------------------------------------
                # Risk Score
                # ------------------------------------------

                risk_score = calculate_duplicate_invoice_risk(
                    amount=amount,
                    vendor=vendor,
                    original_doc=original_invoice,
                    duplicate_doc=duplicate_invoice,
                    original_status=record.get('OriginalStatus'),
                    duplicate_status=record.get('DuplicateStatus'),
                    original_date=document_date,
                    duplicate_date=document_date,
                    record=record
                )

                risk_level = (
                    'CRITICAL' if risk_score >= 90 else
                    'HIGH' if risk_score >= 75 else
                    'MEDIUM' if risk_score >= 50 else
                    'LOW'
                )

                # ------------------------------------------
                # Transaction ID
                # ------------------------------------------

                transaction_id = (
                    f"TXN-{original_invoice}-{duplicate_invoice}"
                )

                # ------------------------------------------
                # Persist to DB (scheduling flow) OR build
                # in-memory dict for display only (live view)
                # ------------------------------------------

                if persist:

                    anomaly, created = (
                        DetectedAnomaly.objects.get_or_create(
                            original_invoice_doc=original_invoice,
                            duplicate_invoice_doc=duplicate_invoice,
                            defaults={
                                'case_id': '',
                                'transaction_id': transaction_id,
                                'document_id': original_invoice,
                                'vendor_name': vendor_name,
                                'vendor_code': vendor,
                                'amount': amount,
                                'currency': currency,
                                'risk_score': risk_score,
                                'risk_level': risk_level,
                                'sap_module': 'FI',
                                'rule': rule,
                                'simulation': simulation,
                                'detected_at': detected_at,
                                'odata_source': record
                            }
                        )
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
                        anomaly.sap_module = 'FI'
                        anomaly.rule = rule
                        anomaly.simulation = simulation
                        anomaly.detected_at = detected_at
                        anomaly.odata_source = record

                        anomaly.save()

                        updated_count += 1

                        debug_info.append(f"Updated: {anomaly.case_id}")

                    else:

                        created_count += 1

                        debug_info.append(f"Created: {anomaly.case_id}")

                    anomaly.refresh_from_db()
                    anomalies_data.append(anomaly.to_dict())

                else:

                    anomalies_data.append({
                        'id': index + 1,
                        'caseId': f"C-{index + 1:04d}",
                        'transactionId': transaction_id,
                        'document': original_invoice,
                        'duplicateDocument': duplicate_invoice or '',
                        'duplicate_invoice_doc': duplicate_invoice or '',
                        'vendor': vendor_name,
                        'vendorCode': vendor,
                        'amount': {
                            'value': float(amount),
                            'currency': currency,
                        },
                        'riskScore': risk_score,
                        'riskLevel': risk_level,
                        'sapModule': 'FI',
                        'detectedAt': (
                            detected_at.isoformat()
                            if hasattr(detected_at, 'isoformat')
                            else str(detected_at)
                        ),
                        'ruleId': rule_id,
                        'simId': sim_id,
                        'reviewed': False,
                        'reviewedBy': None,
                        'reviewedAt': None,
                        'notes': None,
                        'raw': record,
                    })

            except Exception as e:

                error_count += 1

                debug_info.append(
                    f"Error record {index}: {str(e)}"
                )

                traceback.print_exc()

        # --------------------------------------------------
        # Final Response
        # --------------------------------------------------

        return JsonResponse({

            "status": "success",

            "message": (
                f"Processed {len(odata_records)} SAP records"
            ),

            "count": len(anomalies_data),

            "created": created_count,

            "updated": updated_count,

            "skipped": skipped_count,

            "errors": error_count,

            "total_records": len(odata_records),

            "anomalies": anomalies_data,

            "storage_status": {
                "stored_in_database": persist,
                "note": (
                    "Stored in sap_detectedanomaly"
                    if persist
                    else "Display only; pass persist=1 to store"
                ),
                "created_new": created_count,
                "updated_existing": updated_count,
                "total_processed": len(anomalies_data)
            },

            "sample_fields": (
                list(odata_records[0].keys())
                if odata_records else []
            ),

            "debug": debug_info[:20]

        })

    except requests.exceptions.RequestException as e:

        return JsonResponse({
            "status": "error",
            "message": str(e),
            "type": "sap_connection_error"
        }, status=503)

    except Exception as e:

        return JsonResponse({
            "status": "error",
            "message": str(e),
            "trace": traceback.format_exc()
        }, status=500)

def calculate_risk_score(amount, change_type, record):
    """
    Calculate risk score for an anomaly based on heuristics
    """
    risk_score = 50  # Base score
    
    # Amount-based scoring
    if amount > 500000:
        risk_score += 30  # Large amounts are suspicious
    elif amount > 250000:
        risk_score += 20
    elif amount > 100000:
        risk_score += 10
    
    # Change type scoring
    if change_type in ['Amount', 'Vendor', 'PaymentTerms']:
        risk_score += 15  # Critical fields
    
    # Unusual time-based scoring
    changed_time = record.get('ChangedOn', '')
    if 'T23' in changed_time or 'T22' in changed_time or 'T00' in changed_time or 'T01' in changed_time:
        risk_score += 10  # Off-hours changes
    
    # Frequency of changes
    num_changes = int(record.get('ChangeCount', 1))
    if num_changes > 5:
        risk_score += 20
    elif num_changes > 3:
        risk_score += 10
    
    # Cap at 100
    return min(risk_score, 100)


def calculate_duplicate_invoice_risk(amount, vendor, original_doc, duplicate_doc, 
                                     original_status, duplicate_status, 
                                     original_date, duplicate_date, record):
    """
    Calculate risk score specifically for duplicate invoices detected via SAP OData
    
    Factors:
    - High amount duplicates (fraud indicator)
    - Same vendor (collusion potential)
    - Similar/same dates (accidental duplicate vs intentional)
    - Invoice status (both paid = high risk)
    - Time gap between duplicates
    """
    risk_score = 50  # Base score for detected duplicate
    
    # Amount-based scoring (higher amounts = higher risk)
    try:
        amount_val = float(amount) if amount else 0
        if amount_val >= 10000:  # Large amount
            risk_score += 35
        elif amount_val >= 5000:
            risk_score += 25
        elif amount_val >= 1000:
            risk_score += 15
        else:
            risk_score += 5
    except:
        pass
    
    # Status-based scoring
    # Status '5' typically means "Open/Not Paid" in SAP
    if original_status == '5' and duplicate_status == '5':
        risk_score += 10  # Both unpaid - both will be processed
    elif str(original_status) != str(duplicate_status):
        risk_score += 5   # One paid, one not - partial fraud
    else:
        risk_score += 20  # Both same status - intentional duplicate
    
    # Date similarity scoring
    try:
        original_ts = parse_sap_date(original_date).timestamp() if parse_sap_date(original_date) else 0
        duplicate_ts = parse_sap_date(duplicate_date).timestamp() if parse_sap_date(duplicate_date) else 0
        
        time_diff_days = abs(original_ts - duplicate_ts) / (24 * 3600) if original_ts and duplicate_ts else 0
        
        if time_diff_days == 0:
            risk_score += 20  # Same day - likely intentional
        elif time_diff_days <= 1:
            risk_score += 15  # Next day - suspicious
        elif time_diff_days <= 7:
            risk_score += 10  # Same week
        else:
            risk_score += 5   # Different week - could be accidental
    except:
        pass
    
    # Vendor tracking (same vendor = higher risk if duplicates)
    if vendor:
        risk_score += 5  # Vendor field populated = deliberate entry
    
    # Cap at 100
    return min(risk_score, 100)


@csrf_exempt
@require_http_methods(["GET"])
def list_detected_anomalies(request):
    """
    Retrieve stored detected anomalies from the database table.
    These are anomalies that were previously fetched from SAP OData and stored.
    
    Query Parameters:
    - rule_id: Filter by associated Rule ID (optional)
    - sim_id: Filter by associated Simulation ID (optional)
    - limit: Max records to return (1-1000, default 100)
    - offset: Number of records to skip (default 0)
    - risk_level: Filter by risk level (LOW, MEDIUM, HIGH, CRITICAL) (optional)
    
    Returns: Stored DetectedAnomaly records from database
    """
    try:
        # Query params
        rule_id = request.GET.get('rule_id', '').strip() or None
        sim_id = request.GET.get('sim_id', '').strip() or None
        risk_level = request.GET.get('risk_level', '').strip() or None
        case_ids_param = request.GET.get('case_ids', '').strip()
        
        try:
            limit = int(request.GET.get('limit', 100))
            limit = min(max(limit, 1), 1000)
        except:
            limit = 100
        
        try:
            offset = int(request.GET.get('offset', 0))
            offset = max(offset, 0)
        except:
            offset = 0
        
        # Build query filter
        filters = {}
        if rule_id:
            filters['rule_id'] = rule_id
        if sim_id:
            filters['simulation__sim_id'] = sim_id
        if risk_level and risk_level in ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL']:
            filters['risk_level'] = risk_level

        case_id_list = [c.strip() for c in case_ids_param.split(',') if c.strip()] if case_ids_param else []
        
        # Query database
        query = DetectedAnomaly.objects.filter(**filters)
        if case_id_list:
            query = query.filter(case_id__in=case_id_list)
        query = query.order_by('-detected_at')
        total_count = query.count()
        
        # Apply pagination
        anomalies = query[offset:offset + limit]
        
        # Convert to dict
        anomalies_data = []
        for a in anomalies:
            try:
                anomalies_data.append(a.to_dict())
            except:
                anomalies_data.append({
                    'caseId': a.case_id,
                    'transactionId': a.transaction_id,
                    'documentId': a.document_id,
                    'vendorName': a.vendor_name,
                    'vendorCode': a.vendor_code,
                    'amount': float(a.amount),
                    'currency': a.currency,
                    'riskScore': a.risk_score,
                    'riskLevel': a.risk_level,
                    'sapModule': a.sap_module,
                    'detectedAt': a.detected_at.isoformat() if a.detected_at else None,
                    'createdAt': a.created_at.isoformat() if a.created_at else None,
                })
        
        return JsonResponse({
            "status": "success",
            # "message": f"Retrieved {len(anomalies_data)} stored anomalies from database",
            "data": anomalies_data,
            "count": len(anomalies_data),
            "anomalies": anomalies_data,
            "total_count": total_count,
            "offset": offset,
            "limit": limit,
            "has_more": (offset + limit) < total_count
        })
    
    except Exception as e:
        import traceback
        return JsonResponse({
            "status": "error",
            "message": str(e),
            "trace": traceback.format_exc()[:500]
        }, status=500)

@csrf_exempt
@require_http_methods(["GET", "PATCH"])
def case_detail(request, case_id):
    """Get or update a single case by case_id."""
    try:
        anomaly = DetectedAnomaly.objects.select_related(
            "assigned_to__user",
            "rule",
        ).get(case_id=case_id)
    except DetectedAnomaly.DoesNotExist:
        return JsonResponse({
            "status": "error",
            "message": f"Case '{case_id}' not found"
        }, status=404)

    if request.method == "GET":
        return JsonResponse({
            "status": "success",
            "data": anomaly.to_dict(),
        })

    try:
        body = json.loads(request.body.decode("utf-8") if request.body else "{}")
    except json.JSONDecodeError:
        return JsonResponse({
            "status": "error",
            "message": "Invalid JSON body"
        }, status=400)

    try:
        old_assignee_id = anomaly.assigned_to_id
        assignee_id = body.get("assigneeId")
        if assignee_id is not None:
            if assignee_id:
                try:
                    security_user = SecurityUser.objects.get(
                        id=assignee_id,
                        status="Active",
                        is_locked=False,
                    )
                except SecurityUser.DoesNotExist:
                    return JsonResponse({
                        "status": "error",
                        "message": f"Assignee user '{assignee_id}' not found",
                    }, status=400)
                anomaly.assigned_to = security_user
                anomaly.assignee = security_user.to_dict()["name"]
            else:
                anomaly.assigned_to = None
                anomaly.assignee = "Unassigned"

            if anomaly.case_status == "New":
                anomaly.case_status = "Investigating"

        status = body.get("status")
        if status:
            valid_statuses = {c[0] for c in DetectedAnomaly.CASE_STATUS_CHOICES}
            if status not in valid_statuses:
                return JsonResponse({
                    "status": "error",
                    "message": f"Invalid status '{status}'"
                }, status=400)
            anomaly.case_status = status

        if "closureStatus" in body:
            closure = body.get("closureStatus")
            valid_closure = {c[0] for c in DetectedAnomaly.CLOSURE_STATUS_CHOICES}
            if closure and closure not in valid_closure:
                return JsonResponse({
                    "status": "error",
                    "message": f"Invalid closure status '{closure}'"
                }, status=400)
            anomaly.closure_status = closure or None

        if anomaly.case_status == "Closed":
            anomaly.reviewed = True
            anomaly.reviewed_by = anomaly.assignee or anomaly.reviewed_by
            anomaly.reviewed_at = timezone.now()

        if body.get("notes"):
            anomaly.notes = body.get("notes")

        anomaly.save()

        new_assignee_id = anomaly.assigned_to_id
        if (
            assignee_id is not None
            and new_assignee_id
            and new_assignee_id != old_assignee_id
            and anomaly.risk_level == "CRITICAL"
        ):
            from sap.services.notification_service import notify_critical_case_assigned

            case_title = (
                anomaly.rule.name if anomaly.rule else anomaly.vendor_name or ""
            )
            notify_critical_case_assigned(
                anomaly.assigned_to,
                anomaly.case_id,
                case_title,
            )

        return JsonResponse({
            "status": "success",
            "data": anomaly.to_dict(),
        })
    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

# ─────────────────────────────────────────────
# SECURITY AUTHENTICATION APIs
# ─────────────────────────────────────────────

def _get_client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "0.0.0.0")

def _request_user_role(request):
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return None
    try:
        return SecurityUser.objects.get(user=request.user).role
    except SecurityUser.DoesNotExist:
        return None


def _get_request_security_user(request):
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return None
    try:
        return SecurityUser.objects.get(user=request.user)
    except SecurityUser.DoesNotExist:
        return None

def _admin_required_response(request):
    if _request_user_role(request) != 'Admin':
        return JsonResponse({
            "status": "error",
            "message": "Only administrators can perform this action",
        }, status=403)
    return None

def _is_email_blocked(email):
    if not email:
        return False

    return FailedLoginAttempt.objects.filter(
        email__iexact=email,
        blocked=True,
    ).exists()

def _sync_security_user_block(email, blocked):
    try:
        security_user = SecurityUser.objects.get(
            user__email__iexact=email
        )
    except SecurityUser.DoesNotExist:
        return

    if blocked:
        security_user.status = "Locked"
        security_user.is_locked = True
        security_user.save()

def _record_failed_login(email, ip_address):
    if not email:
        return

    failed_login = (
        FailedLoginAttempt.objects.filter(email=email)
        .order_by("-last_attempt")
        .first()
    )

    if failed_login:
        failed_login.attempts += 1
        failed_login.ip_address = ip_address
        failed_login.save()
        return

    FailedLoginAttempt.objects.create(
        email=email,
        ip_address=ip_address,
        attempts=1,
        blocked=False,
    )


# SECURITY STATS

@csrf_exempt
@require_http_methods(["GET"])
def get_security_stats(request):

    try:
        one_hour_ago = timezone.now() - timedelta(hours=1)
        one_day_ago = timezone.now() - timedelta(hours=24)

        active_sessions = SecurityUser.objects.filter(
            status="Active"
        ).count()

        failed_logins_1h = FailedLoginAttempt.objects.filter(
            last_attempt__gte=one_hour_ago
        ).count()

        waf_blocked = FailedLoginAttempt.objects.filter(
            blocked=True,
            last_attempt__gte=one_day_ago,
        ).count()

        return JsonResponse({
            "status": "success",
            "stats": {
                "activeSessions": active_sessions,
                "failedLogins1h": failed_logins_1h,
                "wafBlocked": waf_blocked,
                "dlpAlerts": 0,
            },
        })

    except Exception as e:

        return JsonResponse({
            "status": "error",
            "message": str(e),
        }, status=500)


# LOGIN API

@csrf_exempt
@require_http_methods(["POST"])
def login_api(request):

    try:

        body = json.loads(request.body)

        email = body.get("email")
        password = body.get("password")

        if not email or not password:

            return JsonResponse({
                "status": "error",
                "message": "Email and password required"
            }, status=400)

        if _is_email_blocked(email):

            return JsonResponse({
                "status": "error",
                "message": "Access blocked due to failed login activity"
            }, status=403)

        try:

            security_user = SecurityUser.objects.get(
                user__email=email
            )

        except SecurityUser.DoesNotExist:
            _record_failed_login(email, _get_client_ip(request))

            return JsonResponse({
                "status": "error",
                "message": "User not found"
            }, status=404)

        client_ip = _get_client_ip(request)

        # CHECK LOCK

        if security_user.is_locked:
            _record_failed_login(email, client_ip)

            return JsonResponse({
                "status": "error",
                "message": "Account locked"
            }, status=403)

        # DJANGO AUTH

        user = authenticate(
            username=security_user.user.username,
            password=password
        )

        if user is None:
            _record_failed_login(email, client_ip)

            return JsonResponse({
                "status": "error",
                "message": "Invalid credentials"
            }, status=401)

        django_login(request, user)
        print("Session Key:", request.session.session_key)
        print("Authenticated:", request.user.is_authenticated)

        security_user.ip_address = client_ip
        security_user.save()

        security_user.refresh_from_db()
        user.refresh_from_db()

        return JsonResponse({
            "status": "success",
            "user": security_user.to_dict()
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


# GET USERS

@csrf_exempt
@require_http_methods(["GET"])
def get_security_users(request):
    try:
        users = SecurityUser.objects.all().order_by("id")
        data = []
        for user in users:
            data.append(
                user.to_dict()
            )

        return JsonResponse({
            "status": "success",
            "users": data
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


# CREATE USER

@csrf_exempt
@require_http_methods(["POST"])
def create_security_user(request):

    try:
        denied = _admin_required_response(request)
        if denied:
            return denied

        body = json.loads(request.body)

        email = body.get("email")
        password = body.get("password")
        role = body.get("role")
        name = body.get("name")

        if not email or not password or not role:
            return JsonResponse({
                "status": "error",
                "message": "Missing required fields"
            }, status=400)

        # CHECK EXISTING USER

        if User.objects.filter(username=email).exists():
            return JsonResponse({
                "status": "error",
                "message": "User already exists"
            }, status=400)

        # CREATE DJANGO USER

        django_user = User.objects.create_user(
            username=email,
            email=email,
            password=password,
            first_name=name or "",
        )

        # CREATE SECURITY USER

        security_user = SecurityUser.objects.create(
            user=django_user,
            role=role,
            status="Active",
            ip_address=_get_client_ip(request),
            is_locked=False
        )

        return JsonResponse({
            "status": "success",
            "message": "User created",
            "user": security_user.to_dict()
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

# UPDATE USER

@csrf_exempt
@require_http_methods(["PATCH"])
def update_security_user(request, user_id):

    try:
        denied = _admin_required_response(request)
        if denied:
            return denied

        security_user = SecurityUser.objects.get(
            id=user_id
        )
        body = json.loads(request.body)
        email = body.get("email")
        role = body.get("role")
        name = body.get("name")

        # update django user
        if email:
            security_user.user.email = email
            security_user.user.username = email

        if name:
            security_user.user.first_name = name

        security_user.user.save()

        # update security fields
        if role:
            security_user.role = role

        security_user.save()

        return JsonResponse({
            "status": "success",
            "message": "User updated",
            "user": security_user.to_dict()
        })

    except SecurityUser.DoesNotExist:
        return JsonResponse({
            "status": "error",
            "message": "User not found"
        }, status=404)

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

# DELETE USER

@csrf_exempt
@require_http_methods(["DELETE"])
def delete_security_user(request, user_id):

    try:
        denied = _admin_required_response(request)
        if denied:
            return denied

        security_user = SecurityUser.objects.get(
            id=user_id
        )
        security_user.user.delete()
        return JsonResponse({
            "status": "success",
            "message": "User deleted"
        })

    except SecurityUser.DoesNotExist:
        return JsonResponse({
            "status": "error",
            "message": "User not found"
        }, status=404)

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


# LOCK / UNLOCK USER

@csrf_exempt
def toggle_user_lock(request, user_id):

    if request.method != "PATCH":
        return JsonResponse(
            {"error": "PATCH required"},
            status=405
        )

    denied = _admin_required_response(request)
    if denied:
        return denied

    try:
        security_user = SecurityUser.objects.get(id=user_id)
        if security_user.status == "Active":
            security_user.status = "Locked"
            security_user.is_locked = True
        else:
            security_user.status = "Active"
            security_user.is_locked = False

        security_user.save()

        return JsonResponse({
            "id": security_user.id,
            "newStatus": security_user.status
        })

    except SecurityUser.DoesNotExist:
        return JsonResponse(
            {"error": "User not found"},
            status=404
        )

#Failed Login Attempts API

@csrf_exempt
@require_http_methods(["GET"])
def get_failed_logins(request):

    try:
        failed_logins = FailedLoginAttempt.objects.all().order_by(
            "-last_attempt"
        )
        data = []
        for item in failed_logins:
            data.append(item.to_dict())

        return JsonResponse({
            "status": "success",
            "failedLogins": data
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

@csrf_exempt
@require_http_methods(["POST"])
def create_failed_login(request):

    try:
        body = json.loads(request.body)
        email = body.get("email")
        ip_address = body.get("ip")
        attempts = body.get("attempts", 1)
        blocked = body.get("blocked", False)
        failed_login = FailedLoginAttempt.objects.create(
            email=email,
            ip_address=ip_address,
            attempts=attempts,
            blocked=blocked
        )

        return JsonResponse({
            "status": "success",
            "message": "Failed login created",
            "data": failed_login.to_dict()
        })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

@csrf_exempt
@require_http_methods(["PATCH"])
def toggle_failed_login_block(request, login_id):

    try:
        denied = _admin_required_response(request)
        if denied:
            return denied

        failed_login = FailedLoginAttempt.objects.get(
            id=login_id
        )
        failed_login.blocked = not failed_login.blocked
        failed_login.save()

        _sync_security_user_block(
            failed_login.email,
            failed_login.blocked,
        )

        return JsonResponse({
            "status": "success",
            "data": failed_login.to_dict()
        })

    except FailedLoginAttempt.DoesNotExist:
        return JsonResponse({
            "status": "error",
            "message": "Record not found"
        }, status=404)

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

@csrf_exempt
@require_http_methods(["DELETE"])
def delete_failed_login(request, login_id):

    try:
        failed_login = FailedLoginAttempt.objects.get(
            id=login_id
        )

        failed_login.delete()

        return JsonResponse({
            "status": "success",
            "message": "Failed login deleted"
        })

    except FailedLoginAttempt.DoesNotExist:
        return JsonResponse({
            "status": "error",
            "message": "Record not found"
        }, status=404)

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

@csrf_exempt
@require_http_methods(["POST"])
@login_required
def logout_api(request):

    logout(request)

    return JsonResponse({
        "success": True
    })

@csrf_exempt
@login_required
@require_http_methods(["GET"])
def notification_stream(request):
    """SSE stream for real-time notifications for the authenticated user."""

    try:
        security_user = SecurityUser.objects.get(user=request.user)
    except SecurityUser.DoesNotExist:
        return JsonResponse({"error": "User not found"}, status=404)

    from sap.services.notification_sse import hub
    import queue as queue_module

    def event_stream():
        subscriber = hub.subscribe(security_user.id)
        try:
            unread_count = Notification.objects.filter(
                recipient=security_user,
                is_read=False,
            ).count()
            yield (
                "event: connected\n"
                f"data: {json.dumps({'unreadCount': unread_count})}\n\n"
            )

            while True:
                try:
                    payload = subscriber.get(timeout=25)
                    yield f"event: notification\ndata: {json.dumps(payload)}\n\n"
                except queue_module.Empty:
                    yield ": keepalive\n\n"
        except GeneratorExit:
            pass
        finally:
            hub.unsubscribe(security_user.id, subscriber)

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@csrf_exempt
@login_required
@require_http_methods(["GET"])
def get_notifications(request):
    """
    Return notifications for a user.
    """

    try:
        security_user = SecurityUser.objects.get(
            user=request.user
        )
    except SecurityUser.DoesNotExist:
        return JsonResponse(
            {"error": "User not found"},
            status=404,
        )

    notifications = Notification.objects.filter(
        recipient=security_user
    ).order_by("-created_at")

    unread_count = notifications.filter(is_read=False).count()

    return JsonResponse(
        {
            "notifications": [
                n.to_dict()
                for n in notifications
            ],
            "unreadCount": unread_count,
        }
    )

@csrf_exempt
@login_required
@require_http_methods(["PATCH"])
def mark_notification_read(request, notification_id):

    security_user = request.user.securityuser

    try:
        notification = Notification.objects.get(
            id=notification_id,
            recipient=security_user,
        )
    except Notification.DoesNotExist:
        return JsonResponse(
            {"error": "Notification not found"},
            status=404,
        )

    notification.is_read = True
    notification.save(update_fields=["is_read"])

    return JsonResponse(
        {
            "success": True,
            "message": "Notification marked as read",
        }
    )

@csrf_exempt
@login_required
@require_http_methods(["PATCH"])
def mark_all_notifications_read(request):

    try:
        security_user = SecurityUser.objects.get(
            user=request.user
        )

    except SecurityUser.DoesNotExist:
        return JsonResponse(
            {"error": "User not found"},
            status=404,
        )

    Notification.objects.filter(
        recipient=security_user,
        is_read=False,
    ).update(
        is_read=True
    )

    return JsonResponse(
        {
            "success": True,
            "message": "All notifications marked as read",
        }
    )


@csrf_exempt
@login_required
@require_http_methods(["DELETE"])
def delete_notification(request, notification_id):
    try:
        security_user = SecurityUser.objects.get(user=request.user)
    except SecurityUser.DoesNotExist:
        return JsonResponse({"error": "User not found"}, status=404)

    try:
        notification = Notification.objects.get(
            id=notification_id,
            recipient=security_user,
        )
    except Notification.DoesNotExist:
        return JsonResponse(
            {"error": "Notification not found"},
            status=404,
        )

    was_unread = not notification.is_read
    notification.delete()

    return JsonResponse(
        {
            "success": True,
            "message": "Notification deleted",
            "wasUnread": was_unread,
        }
    )