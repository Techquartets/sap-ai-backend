from django.contrib import admin
from .models import (
    Rule,
    RuleSimulation,
    RuleSchedule,
    Transaction,
    MonitoringSession,
    RuleExecution,
    Alert,
    DetectedAnomaly,
    SecurityUser,
    FailedLoginAttempt,
)

# ─────────────────────────────────────────────
# RULE SIMULATION INLINE
# ─────────────────────────────────────────────

class RuleSimulationInline(admin.TabularInline):
    model = RuleSimulation
    extra = 0
    readonly_fields = ("run_at",)


# ─────────────────────────────────────────────
# RULE EXECUTION INLINE
# ─────────────────────────────────────────────

class RuleExecutionInline(admin.TabularInline):
    model = RuleExecution
    extra = 0
    readonly_fields = ("executed_at",)


# ─────────────────────────────────────────────
# ALERT INLINE
# ─────────────────────────────────────────────

class AlertInline(admin.TabularInline):
    model = Alert
    extra = 0
    readonly_fields = ("created_at",)


# ─────────────────────────────────────────────
# DETECTED ANOMALY ADMIN
# ─────────────────────────────────────────────

@admin.register(DetectedAnomaly)
class DetectedAnomalyAdmin(admin.ModelAdmin):
    list_display = (
        "case_id",
        "vendor_name",
        "amount",
        "currency",
        "risk_score",
        "risk_level",
        "sap_module",
        "detected_at",
        "reviewed",
    )

    list_filter = (
        "risk_level",
        "sap_module",
        "reviewed",
        "currency",
        "detected_at",
    )

    search_fields = (
        "case_id",
        "transaction_id",
        "document_id",
        "vendor_name",
        "vendor_code",
    )

    readonly_fields = (
        "case_id",
        "created_at",
        "updated_at",
    )

    ordering = ("-detected_at",)

    fieldsets = (
        ("Case Info", {
            "fields": ("case_id", "transaction_id", "document_id")
        }),
        ("Vendor Details", {
            "fields": ("vendor_name", "vendor_code")
        }),
        ("Financial Info", {
            "fields": ("amount", "currency")
        }),
        ("Risk", {
            "fields": ("risk_score", "risk_level", "sap_module")
        }),
        ("Relations", {
            "fields": ("rule", "simulation")
        }),
        ("OData", {
            "fields": ("odata_source",)
        }),
        ("Review", {
            "fields": ("reviewed", "reviewed_by", "reviewed_at", "notes")
        }),
        ("Timestamps", {
            "fields": ("detected_at", "created_at", "updated_at")
        }),
    )


# ─────────────────────────────────────────────
# RULE ADMIN (CORE MODEL)
# ─────────────────────────────────────────────

@admin.register(Rule)
class RuleAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "module",
        "status",
        "lifecycle",
        "risk",
        "version",
        "deployed_env",
        "cds_code_filename",
    )

    search_fields = (
        "id",
        "name",
        "rule_name",
        "cds_code",
        "cds_code_filename",
        "cds_baseinfo_filename",
        "cds_xml_filename",
        "cds_g4ba_filename",
        "cds_srvd_filename",
        "cds_srvd_srvdsrv_filename",
        "cds_srvb_filename",
    )

    list_filter = (
        "status",
        "lifecycle",
        "module",
        "risk",
    )

    readonly_fields = ("created_date", "updated_date", "activated_at")

    fieldsets = (
        ("Rule Info", {
            "fields": ("id", "name", "rule_name", "description", "origin")
        }),
        ("Lifecycle & Status", {
            "fields": ("status", "lifecycle", "version")
        }),
        ("Module & Risk", {
            "fields": ("module", "risk")
        }),
        ("Generated Artifacts — Filenames", {
            "fields": (
                "cds_code_filename",
                "cds_baseinfo_filename",
                "cds_xml_filename",
                "cds_g4ba_filename",
                "cds_srvd_filename",
                "cds_srvd_srvdsrv_filename",
                "cds_srvb_filename",
            ),
            "description": "Filenames used when persisting / deploying generated CDS artifacts",
        }),
        ("Generated Artifacts — Content", {
            "fields": (
                "cds_code",
                "cds_baseinfo",
                "cds_xml",
                "cds_g4ba",
                "cds_srvd",
                "cds_srvd_srvdsrv",
                "cds_srvb",
                "cds_srvb_xml",
            ),
            "description": (
                "Full generated SAP artifacts: DDLS (.asddls), baseinfo, DDLS XML, "
                "G4BA, service definition (.srvd / .srvdsrv), and service binding (.srvb)"
            ),
        }),
        ("Thresholds", {
            "fields": ("thresholds", "dynamic_parameters")
        }),
        ("Deployment", {
            "fields": ("deployed_env", "activated_at", "rule_id")
        }),
        ("System Info", {
            "fields": ("created_by", "created_date", "updated_date")
        }),
    )
# ─────────────────────────────────────────────
# TRANSACTION ADMIN
# ─────────────────────────────────────────────

@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        "transaction_id",
        "amount",
        "customer_id",
        "location",
        "is_fraud",
        "detected_by_rule",
        "timestamp",
    )

    list_filter = (
        "is_fraud",
        "timestamp",
    )

    search_fields = (
        "transaction_id",
        "customer_id",
        "location",
    )

    readonly_fields = (
        "created_at",
    )

    ordering = ("-timestamp",)


# ─────────────────────────────────────────────
# MONITORING SESSION ADMIN
# ─────────────────────────────────────────────

@admin.register(MonitoringSession)
class MonitoringSessionAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "started_at",
        "stopped_at",
        "is_running",
        "poll_interval",
    )

    list_filter = (
        "is_running",
        "started_at",
    )

    readonly_fields = (
        "started_at",
    )


# ─────────────────────────────────────────────
# RULE EXECUTION ADMIN
# ─────────────────────────────────────────────

@admin.register(RuleExecution)
class RuleExecutionAdmin(admin.ModelAdmin):
    list_display = (
        "rule",
        "status",
        "total_transactions_scanned",
        "suspicious_transactions_count",
        "executed_at",
    )

    list_filter = (
        "status",
        "executed_at",
    )

    search_fields = (
        "rule__name",
    )

    readonly_fields = (
        "executed_at",
    )


# ─────────────────────────────────────────────
# ALERT ADMIN
# ─────────────────────────────────────────────

@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = (
        "rule",
        "transaction",
        "severity",
        "acknowledged",
        "created_at",
    )

    list_filter = (
        "severity",
        "acknowledged",
        "created_at",
    )

    search_fields = (
        "rule__name",
        "transaction__transaction_id",
    )

    readonly_fields = (
        "created_at",
    )

# ─────────────────────────────────────────────
# RULE SIMULATION ADMIN
# ─────────────────────────────────────────────

@admin.register(RuleSimulation)
class RuleSimulationAdmin(admin.ModelAdmin):
    list_display = (
        "sim_id",
        "rule",
        "environment",
        "mode",
        "transactions_scanned",
        "false_positive_rate",
        "anomalies_detected",
        "run_at",
    )

    list_filter = (
        "environment",
        "mode",
        "run_at",
    )

    search_fields = (
        "sim_id",
        "rule__name",
    )

    readonly_fields = (
        "run_at",
    )


@admin.register(RuleSchedule)
class RuleScheduleAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "rule",
        "schedule_type",
        "run_at",
        "environment",
        "status",
        "created_at",
    )
    list_filter = ("status", "schedule_type", "environment")
    search_fields = ("rule__id", "rule__name")
    readonly_fields = ("created_at", "updated_at", "started_at", "finished_at")


@admin.register(SecurityUser)
class SecurityUserAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "role", "status", "is_locked", "ip_address")
    list_filter = ("role", "status", "is_locked")
    search_fields = ("user__email", "user__first_name")


@admin.register(FailedLoginAttempt)
class FailedLoginAttemptAdmin(admin.ModelAdmin):
    list_display = ("id", "email", "ip_address", "attempts", "blocked", "last_attempt")
    list_filter = ("blocked",)
