from django.contrib import admin
from .models import (
    Rule,
    RuleSimulation,
    Transaction,
    MonitoringSession,
    RuleExecution,
    Alert,
    DetectedAnomaly,
    SecurityUser,
    FailedLoginAttempt,
    Notification,
    LLMSettings,
    LLMModelPricing,
    BYOLLMBudget,
    PlatformLLMBudget,
    UserLLMUsage,
    LLMUsage,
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
    )

    search_fields = ("id", "name", "cds_code")

    list_filter = (
        "status",
        "lifecycle",
        "module",
        "risk",
    )

    readonly_fields = ("created_date", "updated_date", "activated_at")

    fieldsets = (
        ("Rule Info", {
            "fields": ("id", "name", "description", "origin")
        }),
        ("Lifecycle & Status", {
            "fields": ("status", "lifecycle", "version")
        }),
        ("Module & Risk", {
            "fields": ("module", "risk")
        }),
        ("🧠 Rule Definition (CDS)", {
            "fields": ("cds_code", "cds_baseinfo", "cds_xml"),
            "description": "SAP CDS rule logic"
        }),
        ("Thresholds", {
            "fields": ("thresholds", "dynamic_parameters")
        }),
        ("Deployment", {
            "fields": ("deployed_env", "activated_at")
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

# ─────────────────────────────────────────────
# SECURITY USER ADMIN
# ─────────────────────────────────────────────

@admin.register(SecurityUser)
class SecurityUserAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "get_username",
        "role",
        "status",
        "ip_address",
        "is_locked",
        "created_by",
        "created_at",
    )
    list_filter = (
        "role",
        "status",
        "created_at",
    )
    search_fields = (
    "user__username",
    "user__email",
    "user__first_name",
    "role",
    "ip_address",
)
    readonly_fields = (
        "created_at",
        "updated_at",
    )
    ordering = ("-created_at",)
    fieldsets = (

        ("User Information", {

            "fields": (
                "user",
                "role",
                "status",
                "is_locked",
            )
        }),
        ("Network Information", {

            "fields": (
                "ip_address",
            )
        }),
        ("Audit Information", {

            "fields": (
                "created_by",
                "created_at",
                "updated_at",
            )
        }),
    )

    def get_username(self, obj):
        return obj.user.email

    get_username.short_description = "Username"

# ─────────────────────────────────────────────
# FAILED LOGIN ATTEMPT ADMIN
# ─────────────────────────────────────────────

@admin.register(FailedLoginAttempt)
class FailedLoginAttemptAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "email",
        "ip_address",
        "attempts",
        "blocked",
        "last_attempt",
    )
    list_filter = (
        "blocked",
        "last_attempt",
    )
    search_fields = (
        "email",
        "ip_address",
    )
    readonly_fields = (
        "created_at",
        "last_attempt",
    )
    ordering = ("-last_attempt",)
    fieldsets = (
        ("Login Information", {

            "fields": (
                "email",
                "ip_address",
            )
        }),
        ("Security", {

            "fields": (
                "attempts",
                "blocked",
            )
        }),
        ("Timestamps", {

            "fields": (
                "created_at",
                "last_attempt",
            )
        }),
    )

# ─────────────────────────────────────────────
# NOTIIFICATIONS ADMIN
# ─────────────────────────────────────────────

@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "recipient",
        "notification_type",
        "severity",
        "is_read",
        "created_at",
    )

    list_filter = (
        "notification_type",
        "severity",
        "is_read",
    )

    search_fields = (
        "title",
        "message",
        "recipient__user__email",
    )

    ordering = (
        "-created_at",
    )


@admin.register(LLMSettings)
class LLMSettingsAdmin(admin.ModelAdmin):
    list_display = (
        "billing_mode",
        "selected_provider",
        "selected_model",
        "active_byol_budget",
        "monthly_budget",
        "warning_threshold",
        "hard_limit",
        "llm_enabled",
        "updated_at",
    )
    readonly_fields = ("updated_at",)


@admin.register(LLMModelPricing)
class LLMModelPricingAdmin(admin.ModelAdmin):
    list_display = (
        "provider",
        "model",
        "prompt_price_per_1m",
        "completion_price_per_1m",
        "is_active",
        "updated_at",
    )
    list_filter = ("provider", "is_active")
    search_fields = ("provider", "model")
    readonly_fields = ("created_at", "updated_at")


@admin.register(BYOLLMBudget)
class BYOLLMBudgetAdmin(admin.ModelAdmin):
    list_display = ("provider", "model", "updated_at")
    readonly_fields = ("created_at", "updated_at")


@admin.register(PlatformLLMBudget)
class PlatformLLMBudgetAdmin(admin.ModelAdmin):
    list_display = (
        "year",
        "month",
        "current_spend",
        "warning_notification_sent",
        "limit_notification_sent",
    )
    readonly_fields = ("created_at",)


@admin.register(UserLLMUsage)
class UserLLMUsageAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "year",
        "month",
        "total_tokens",
        "total_cost",
        "request_count",
    )
    readonly_fields = ("updated_at",)


@admin.register(LLMUsage)
class LLMUsageAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "user",
        "provider",
        "model",
        "agent_name",
        "total_tokens",
        "cost",
        "success",
    )
    list_filter = ("provider", "success", "agent_name")
    readonly_fields = ("created_at",)