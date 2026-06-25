from django.urls import path
from .views import (
    test_sap_connection, 
    sap_api, 
    rule_agent_api,
    realtime_sap_stream,
    sap_realtime_data,
    start_realtime_monitoring,
    stop_realtime_monitoring,
    apply_rule_to_sap,
    execute_rule_on_sap_data,
    complete_fraud_detection_flow,
    get_detected_anomalies,
    list_detected_anomalies,
    case_detail
)
from .rule_views import (
    rules_list,
    rule_detail,
    run_simulation,
    activate_rule,
    deploy_rule,
    rule_statistics,
    generate_test_data,
    create_rule_schedule,
    list_rule_schedules,
)

urlpatterns = [
    path("test-sap/", test_sap_connection),
    path("api/", sap_api),
    path("rule-agent/", rule_agent_api),
    path("rule-agent/apply/", apply_rule_to_sap),
    path("rule-agent/execute/", execute_rule_on_sap_data),
    path("rule-agent/complete-flow/", complete_fraud_detection_flow),
    path("realtime/stream/", realtime_sap_stream),
    path("realtime/data/", sap_realtime_data),
    path("realtime/start/", start_realtime_monitoring),
    path("realtime/stop/", stop_realtime_monitoring),
    path("anomalies/detected/", get_detected_anomalies, name='get_detected_anomalies'),
    path("anomalies/list/", list_detected_anomalies, name='list_detected_anomalies'),
    path("cases/<str:case_id>/", case_detail, name='case_detail'),
    
    # Rule CRUD endpoints (static paths before <rule_id> catch-all)
    path("rules/", rules_list, name='rules_list'),
    path("rules/statistics/", rule_statistics, name='rule_statistics'),
    path("rules/schedules/", create_rule_schedule, name='create_rule_schedule'),
    path("rules/schedules/list/", list_rule_schedules, name='list_rule_schedules'),
    path("rules/<str:rule_id>/", rule_detail, name='rule_detail'),
    path("rules/<str:rule_id>/simulate/", run_simulation, name='run_simulation'),
    path("rules/<str:rule_id>/activate/", activate_rule, name='activate_rule'),
    path("rules/<str:rule_id>/deploy/", deploy_rule, name='deploy_rule'),
    path("generate-test-data/", generate_test_data, name='generate_test_data'),
]