from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User


class Rule(models.Model):
    """Enhanced fraud detection rules for SAP with full lifecycle management"""
    STATUS_CHOICES = [
        ('DRAFT', 'Draft'),
        ('SIMULATION', 'Simulation'),
        ('ACTIVE', 'Active'),
        ('DEPLOYED', 'Deployed'),
        ('ARCHIVED', 'Archived'),
    ]
    
    RISK_CHOICES = [
        ('LOW', 'Low'),
        ('MEDIUM', 'Medium'),
        ('HIGH', 'High'),
        ('CRITICAL', 'Critical'),
    ]
    
    MODULE_CHOICES = [
        ('FI', 'Financial Accounting'),
        ('CO', 'Controlling'),
        ('MM', 'Materials Management'),
        ('SD', 'Sales & Distribution'),
        ('HR', 'Human Resources'),
        ('PM', 'Plant Maintenance'),
        ('PP', 'Production Planning'),
    ]
    LIFECYCLE_CHOICES = [
    ('CREATED', 'Created'),
    ('SIMULATION', 'Simulation'),
    ('DEPLOYED', 'Deployed'),
    ('ACTIVE', 'Active'),
    ('ARCHIVED', 'Archived'),
    ]
    
    # Core fields
    id = models.CharField(max_length=100, primary_key=True)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')
    lifecycle = models.CharField(max_length=20, choices=LIFECYCLE_CHOICES, default='CREATED')
    
    # Rule configuration
    module = models.CharField(max_length=10, choices=MODULE_CHOICES, default='FI')
    risk = models.CharField(max_length=20, choices=RISK_CHOICES, default='MEDIUM')
    version = models.CharField(max_length=50, default='1.0.0')
    origin = models.CharField(max_length=100, blank=True, null=True)  # 'AI Architect', 'System', etc
    
    # Fields stored as JSON
    thresholds = models.JSONField(default=dict, help_text='Contains: amountThreshold, frequencyLimit, timeWindow, varianceThreshold')
    dynamic_parameters = models.JSONField(default=dict, help_text='Contains dynamic parameters for the CDS view')
    
    # CDS/SAP code
    cds_code = models.TextField(blank=True, null=True)
    cds_baseinfo = models.TextField(blank=True, null=True)  # Store generated baseinfo JSON for reference
    cds_xml = models.TextField(blank=True, null=True)  # Store generated ABAP
    cds_srvd = models.TextField(blank=True, null=True)  # OData service definition source
    cds_srvb = models.TextField(blank=True, null=True)  # OData service binding metadata
    
    # Metadata
    created_date = models.DateTimeField(auto_now_add=True)
    updated_date = models.DateTimeField(auto_now=True)
    created_by = models.CharField(max_length=255, default='System')
    
    # Deployment tracking
    deployed_env = models.CharField(max_length=100, blank=True, null=True)  # 'QA', 'DEV', 'PROD'
    activated_at = models.DateTimeField(null=True, blank=True)
    
    # For backward compatibility with existing code
    rule_name = models.CharField(max_length=255, blank=True, null=True)  # Alias for name
    rule_definition = models.TextField(blank=True, null=True)  # Alias for cds_code
    rule_id = models.CharField(max_length=100, unique=True, null=True, blank=True)  # SAP-assigned ID
    
    class Meta:
        ordering = ['-created_date']
        indexes = [
            models.Index(fields=['status', '-created_date']),
            models.Index(fields=['module']),
        ]
        verbose_name = 'Fraud Detection Rule'
        verbose_name_plural = 'Fraud Detection Rules'

    def save(self, *args, **kwargs):
        # Sync rule_name with name for backward compatibility
        if not self.rule_name:
            self.rule_name = self.name
        if not self.rule_definition:
            self.rule_definition = self.cds_code or ''
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.status}) - {self.module}"
    
    def to_dict(self):
        """Serialize to frontend-compatible format"""
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'status': self.status,
            'lifecycle': self.lifecycle,
            'module': self.module,
            'risk': self.risk,
            'version': self.version,
            'origin': self.origin,
            'thresholds': self.thresholds,
            'cdsCode': self.cds_code,
            'cdsBaseinfo': self.cds_baseinfo,
            'cdsXml': self.cds_xml,
            'cdsSrvd': self.cds_srvd,
            'cdsSrvb': self.cds_srvb,
            'dynamicParameters': self.dynamic_parameters,
            'createdDate': self.created_date.isoformat(),
            'createdBy': self.created_by,
            'deployedEnv': self.deployed_env,
            'activatedAt': self.activated_at.isoformat() if self.activated_at else None,
            'simulationHistory': list(self.simulations.values()),  # Related simulations
        }


# Keep old model name as alias for backward compatibility
class FraudDetectionRule(Rule):
    """Backward compatibility alias for Rule model"""
    class Meta:
        proxy = True


class RuleSimulation(models.Model):
    """Tracks simulation results for rules"""
    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name='simulations')
    sim_id = models.CharField(max_length=100, unique=True)
    environment = models.CharField(max_length=50)  # 'QA', 'DEV', 'PROD'
    mode = models.CharField(max_length=20, default='test')  # 'test' or 'live'
    run_at = models.DateTimeField(auto_now_add=True)
    
    # Simulation results
    transactions_scanned = models.IntegerField(default=0)
    false_positive_rate = models.FloatField(default=0.0)
    performance = models.CharField(max_length=100, default='< 90ms')
    anomalies_detected = models.IntegerField(default=0)
    
    # Date range for simulation (if applicable)
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    dynamic_params = models.JSONField(
        default=dict,
        blank=True,
        help_text='CDS parameter values used during live simulation',
    )
    
    class Meta:
        ordering = ['-run_at']
    
    def to_dict(self):
        """Serialize to frontend-compatible format"""
        return {
            'simId': self.sim_id,
            'ruleId': self.rule.id,
            'environment': self.environment,
            'mode': self.mode,
            'runAt': self.run_at.isoformat(),
            'transactionsScanned': self.transactions_scanned,
            'falsePositiveRate': self.false_positive_rate,
            'performance': self.performance,
            'anomaliesDetected': self.anomalies_detected,
            'dateRange': {
                'from': self.date_from.isoformat() if self.date_from else '',
                'to': self.date_to.isoformat() if self.date_to else '',
            },
            'dynamicParams': self.dynamic_params,
        }
    
    def __str__(self):
        return f"Simulation {self.sim_id} for {self.rule.name} ({self.environment})"


class Transaction(models.Model):
    """Stores SAP transaction data"""
    transaction_id = models.CharField(max_length=100, unique=True)
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    timestamp = models.DateTimeField()
    customer_id = models.CharField(max_length=100)
    location = models.CharField(max_length=255)
    is_fraud = models.BooleanField(default=False)
    detected_by_rule = models.ForeignKey(
        Rule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transactions'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['is_fraud', '-timestamp']),
            models.Index(fields=['customer_id']),
        ]

    def __str__(self):
        return f"Transaction {self.transaction_id} - ${self.amount}"


class MonitoringSession(models.Model):
    """Tracks real-time monitoring sessions"""
    started_at = models.DateTimeField(auto_now_add=True)
    stopped_at = models.DateTimeField(null=True, blank=True)
    poll_interval = models.IntegerField(default=5)  # in seconds
    is_running = models.BooleanField(default=False)

    class Meta:
        ordering = ['-started_at']

    def __str__(self):
        status = "Running" if self.is_running else "Stopped"
        return f"Monitoring Session ({status}) - Started: {self.started_at}"


class RuleSchedule(models.Model):
    """Scheduled execution of rule actions (one-time or recurring)."""
    SCHEDULE_TYPE_CHOICES = [
        ('ONE_TIME', 'One-Time'),
        ('RECURRING', 'Recurring'),
    ]
    FREQUENCY_CHOICES = [
        ('DAILY', 'Daily'),
        ('WEEKLY', 'Weekly'),
        ('MONTHLY', 'Monthly'),
    ]
    DAY_OF_WEEK_CHOICES = [
        ('MON', 'Monday'),
        ('TUE', 'Tuesday'),
        ('WED', 'Wednesday'),
        ('THU', 'Thursday'),
        ('FRI', 'Friday'),
        ('SAT', 'Saturday'),
        ('SUN', 'Sunday'),
    ]

    id = models.CharField(max_length=100, primary_key=True)
    rule_ids = models.JSONField(default=list, help_text='List of rule IDs to execute')
    schedule_type = models.CharField(max_length=20, choices=SCHEDULE_TYPE_CHOICES)
    environment = models.CharField(max_length=50)
    frequency = models.CharField(max_length=20, choices=FREQUENCY_CHOICES, blank=True, null=True)
    day_of_week = models.CharField(max_length=3, choices=DAY_OF_WEEK_CHOICES, blank=True, null=True)
    day_of_month = models.PositiveSmallIntegerField(blank=True, null=True)
    from_date = models.DateField(blank=True, null=True)
    to_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    cron_expression = models.CharField(max_length=100, blank=True, default='')
    name = models.CharField(max_length=255, blank=True, default='')
    execution_time = models.TimeField(
        blank=True,
        null=True,
        help_text='Clock time for scheduled runs (local timezone)',
    )
    parameter_values = models.JSONField(
        default=dict,
        blank=True,
        help_text='CDS parameter values per rule ID for scheduled runs',
    )
    is_active = models.BooleanField(default=True)
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(blank=True, null=True)
    last_run_at = models.DateTimeField(blank=True, null=True)
    next_run_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['is_active', 'next_run_at']),
        ]

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'ruleIds': self.rule_ids,
            'type': self.schedule_type,
            'environment': self.environment,
            'frequency': self.frequency,
            'dayOfWeek': self.day_of_week,
            'dayOfMonth': self.day_of_month,
            'fromDate': self.from_date.isoformat() if self.from_date else None,
            'toDate': self.to_date.isoformat() if self.to_date else None,
            'endDate': self.end_date.isoformat() if self.end_date else None,
            'cronExpression': self.cron_expression,
            'executionTime': self.execution_time.strftime('%H:%M') if self.execution_time else None,
            'parameterValues': self.parameter_values,
            'isActive': self.is_active,
            'isArchived': self.is_archived,
            'archivedAt': self.archived_at.isoformat() if self.archived_at else None,
            'lastRunAt': self.last_run_at.isoformat() if self.last_run_at else None,
            'nextRunAt': self.next_run_at.isoformat() if self.next_run_at else None,
            'createdAt': self.created_at.isoformat(),
        }

    def __str__(self):
        return f"Schedule {self.id} ({self.schedule_type}) — {len(self.rule_ids)} rule(s)"

class RuleExecution(models.Model):
    """Tracks when rules are executed on SAP data"""
    STATUS_CHOICES = [
        ('SUCCESS', 'Success'),
        ('FAILED', 'Failed'),
        ('PARTIAL', 'Partial'),
    ]

    rule = models.ForeignKey(
        Rule,
        on_delete=models.CASCADE,
        related_name='executions'
    )
    schedule = models.ForeignKey(
        'RuleSchedule',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='executions',
    )
    environment = models.CharField(max_length=50, blank=True, default='')
    executed_at = models.DateTimeField(auto_now_add=True)
    total_transactions_scanned = models.IntegerField(default=0)
    suspicious_transactions_count = models.IntegerField(default=0)
    case_ids = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='SUCCESS')
    error_message = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ['-executed_at']

    def to_dict(self):
        return {
            'id': self.id,
            'scheduleId': self.schedule_id,
            'scheduleName': self.schedule.name if self.schedule else None,
            'ruleId': self.rule_id,
            'ruleName': self.rule.name if self.rule else None,
            'environment': self.environment,
            'executedAt': self.executed_at.isoformat(),
            'transactionsScanned': self.total_transactions_scanned,
            'anomaliesDetected': self.suspicious_transactions_count,
            'caseIds': self.case_ids or [],
            'status': self.status,
            'errorMessage': self.error_message,
        }

    def __str__(self):
        return f"Execution of {self.rule.name} - {self.executed_at}"


class Alert(models.Model):
    """Fraud alerts/suspicious transactions"""
    SEVERITY_CHOICES = [
        ('LOW', 'Low'),
        ('MEDIUM', 'Medium'),
        ('HIGH', 'High'),
        ('CRITICAL', 'Critical'),
    ]

    rule = models.ForeignKey(
        Rule,
        on_delete=models.CASCADE,
        related_name='alerts'
    )
    transaction = models.ForeignKey(
        Transaction,
        on_delete=models.CASCADE,
        related_name='alerts'
    )
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES, default='MEDIUM')
    created_at = models.DateTimeField(auto_now_add=True)
    acknowledged = models.BooleanField(default=False)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.CharField(max_length=255, blank=True, null=True)
    notes = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['acknowledged', '-created_at']),
        ]

    def __str__(self):
        return f"Alert for Transaction {self.transaction.transaction_id} - {self.severity}"


class DetectedAnomaly(models.Model):
    """
    Stores anomalies/fraud cases detected from SAP OData endpoint.
    Represents detected changes in sales orders (VBCHG data).
    """
    RISK_LEVEL_CHOICES = [
        ('LOW', 'Low'),
        ('MEDIUM', 'Medium'),
        ('HIGH', 'High'),
        ('CRITICAL', 'Critical'),
    ]
    
    MODULE_CHOICES = [
        ('FI', 'Financial Accounting'),
        ('CO', 'Controlling'),
        ('MM', 'Materials Management'),
        ('SD', 'Sales & Distribution'),
        ('HR', 'Human Resources'),
        ('PM', 'Plant Maintenance'),
        ('PP', 'Production Planning'),
    ]
    
    # Anomaly identifiers
    case_id = models.CharField(max_length=100, blank=True, default='')  # C-0001, C-0002, etc (auto-generated)
    transaction_id = models.CharField(max_length=100)  # TXN-1777279380164-000001
    document_id = models.CharField(max_length=100)  # DOC3946335
    
    # Store original invoice references for unique identification
    original_invoice_doc = models.CharField(max_length=100, blank=True)
    duplicate_invoice_doc = models.CharField(max_length=100, blank=True)
    
    # Vendor/Supplier information
    vendor_name = models.CharField(max_length=255)
    vendor_code = models.CharField(max_length=50)
    
    # Financial details
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    currency = models.CharField(max_length=3, default='USD')  # GBP, EUR, USD, etc.
    
    # Risk assessment
    risk_score = models.IntegerField(help_text="Risk score 0-100")  # 89, 95, etc.
    risk_level = models.CharField(max_length=20, choices=RISK_LEVEL_CHOICES, default='MEDIUM')
    
    # SAP Module
    sap_module = models.CharField(max_length=10, choices=MODULE_CHOICES, default='SD')
    
    # Detection details
    rule = models.ForeignKey(
        Rule,
        on_delete=models.CASCADE,
        related_name='detected_anomalies',
        null=True,
        blank=True
    )
    simulation = models.ForeignKey(
        RuleSimulation,
        on_delete=models.CASCADE,
        related_name='detected_anomalies',
        null=True,
        blank=True
    )
    
    # OData source fields (store raw data if needed)
    odata_source = models.JSONField(default=dict, blank=True, null=True)
    
    # Detection and timestamps
    detected_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    # Case workflow tracking
    CASE_STATUS_CHOICES = [
        ('New', 'New'),
        ('Investigating', 'Investigating'),
        ('AI Assisted', 'AI Assisted'),
        ('Escalated', 'Escalated'),
        ('Closed', 'Closed'),
    ]
    CLOSURE_STATUS_CHOICES = [
        ('Confirmed', 'Confirmed'),
        ('False Positive', 'False Positive'),
        ('No Action Needed', 'No Action Needed'),
    ]

    assignee = models.CharField(max_length=255, blank=True, default='Unassigned')
    assigned_to = models.ForeignKey(
        'SecurityUser',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_cases',
    )
    case_status = models.CharField(max_length=32, choices=CASE_STATUS_CHOICES, default='New')
    closure_status = models.CharField(
        max_length=32,
        choices=CLOSURE_STATUS_CHOICES,
        blank=True,
        null=True,
    )

    # Status tracking
    reviewed = models.BooleanField(default=False)
    reviewed_by = models.CharField(max_length=255, blank=True, null=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, null=True)
    
    class Meta:
        ordering = ['-detected_at']
        unique_together = [['original_invoice_doc', 'duplicate_invoice_doc']]  # Unique by invoice pair
        indexes = [
            models.Index(fields=['risk_score', '-detected_at']),
            models.Index(fields=['vendor_code']),
            models.Index(fields=['rule', '-detected_at']),
            models.Index(fields=['original_invoice_doc', 'duplicate_invoice_doc']),
        ]
    
    def save(self, *args, **kwargs):
        """Auto-generate sequential case_id if not set"""
        # Save first to get the pk if this is a new instance
        is_new = self.pk is None

        super().save(*args, **kwargs)

        # Generate case_id AFTER first save
        if is_new and (not self.case_id or self.case_id == ''):
            self.case_id = f'C-{self.pk:04d}'
            super().save(update_fields=['case_id'])
    
    # def __str__(self):
    #     return f"{self.case_id} - {self.vendor_name} ({self.amount} {self.currency})"
    #     verbose_name = 'Detected Anomaly'
        # verbose_name_plural = 'Detected Anomalies'
        # Allow duplicate case_id entries (remove unique constraint if any)
        # unique_together fields removed to allow updates
    
    def __str__(self):
        return f"{self.case_id} - {self.vendor_name} ({self.risk_score})"

    def _assignee_display(self):
        if self.assigned_to_id:
            return self.assigned_to.to_dict()["name"]
        if self.assignee and self.assignee != "Unassigned":
            return self.assignee
        return "Unassigned"
    
    def to_dict(self):
        """Serialize to frontend-compatible format"""
        return {
            'id': self.id,
            'caseId': self.case_id,
            'transactionId': self.transaction_id,
            'document': self.document_id,
            'duplicateDocument': self.duplicate_invoice_doc or '',
            'duplicate_invoice_doc': self.duplicate_invoice_doc or '',
            'vendor': self.vendor_name,
            'vendorCode': self.vendor_code,
            'amount': {
                'value': float(self.amount),
                'currency': self.currency,
            },
            'riskScore': self.risk_score,
            'riskLevel': self.risk_level,
            'sapModule': self.sap_module,
            'detectedAt': self.detected_at.isoformat(),
            'ruleId': self.rule.id if self.rule else None,
            'simId': self.simulation.sim_id if self.simulation else None,
            'assignee': self._assignee_display(),
            'assigneeId': self.assigned_to_id,
            'caseStatus': self.case_status,
            'status': self.case_status,
            'closureStatus': self.closure_status,
            'reviewed': self.reviewed,
            'reviewedBy': self.reviewed_by,
            'reviewedAt': self.reviewed_at.isoformat() if self.reviewed_at else None,
            'notes': self.notes,
            'raw': self.odata_source,
        }

class SecurityUser(models.Model):

    ROLE_CHOICES = [
        ('Admin', 'Admin'),
        ('Investigator', 'Investigator'),
        ('Analyst', 'Analyst'),
        ('Manager', 'Manager'),
        ('Task Processor', 'Task Processor'),
    ]
    STATUS_CHOICES = [
        ('Active', 'Active'),
        ('Locked', 'Locked'),
    ]
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE
    )
    role = models.CharField(
        max_length=50,
        choices=ROLE_CHOICES,
        default='Analyst'
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='Active'
    )
    ip_address = models.CharField(
        max_length=100,
        default='0.0.0.0'
    )
    is_locked = models.BooleanField(
        default=False
    )
    created_by = models.CharField(
        max_length=255,
        default='System'
    )
    created_at = models.DateTimeField(
        auto_now_add=True
    )
    updated_at = models.DateTimeField(
        auto_now=True
    )

    def __str__(self):
        return f"{self.user.email} - {self.role}"

    def _format_login_time(self, dt):
        if not dt:
            return "--:--"
        from django.utils import timezone
        local_dt = timezone.localtime(dt)
        return local_dt.strftime("%b %d, %H:%M IST")

    def to_dict(self):
        last_login = self.user.last_login
        login_time = self._format_login_time(last_login)
        return {
            "id": self.id,
            "name": (
                self.user.first_name
                if self.user.first_name
                else self.user.email.split("@")[0]
            ),
            "email": self.user.email,
            "role": self.role,
            "ip": self.ip_address,
            "loginTime": login_time,
            "lastLogin": login_time,
            "status": self.status,
            "is_locked": self.is_locked,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

class FailedLoginAttempt(models.Model):
    email = models.EmailField()
    ip_address = models.CharField(
        max_length=100
    )
    attempts = models.IntegerField(
        default=0
    )
    last_attempt = models.DateTimeField(
        auto_now=True
    )
    blocked = models.BooleanField(
        default=False
    )
    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return f"{self.email} - {self.attempts}"

    def to_dict(self):
        from django.utils import timezone
        local_dt = timezone.localtime(self.last_attempt)
        return {
            "id": self.id,
            "email": self.email,
            "ip": self.ip_address,
            "attempts": self.attempts,
            "lastAttempt": local_dt.strftime("%b %d, %H:%M IST"),
            "blocked": self.blocked
        }

class Notification(models.Model):

    TYPE_CHOICES = [
        ("SCHEDULE_FAILED", "Schedule Failed"),
        ("SCHEDULER_STOPPED", "Scheduler Stopped"),
        ("CASE_ASSIGNED", "Critical Case Assigned"),
        ("LLM_BUDGET_WARNING", "LLM Budget Warning"),
        ("LLM_BUDGET_EXHAUSTED", "LLM Budget Exhausted"),
        ("LLM_USER_ALLOCATION_EXHAUSTED", "LLM User Allocation Exhausted"),
        ("BYOL_INVALID_API_KEY", "BYOL Invalid API Key"),
        ("BYOL_CREDITS_EXHAUSTED", "BYOL Credits Exhausted"),
    ]

    SEVERITY_CHOICES = [
        ("CRITICAL", "Critical"),
        ("WARNING", "Warning"),
        ("INFO", "Info"),
    ]

    recipient = models.ForeignKey(
        SecurityUser,
        on_delete=models.CASCADE,
        related_name="notifications"
    )

    notification_type = models.CharField(
        max_length=50,
        choices=TYPE_CHOICES
    )

    severity = models.CharField(
        max_length=20,
        choices=SEVERITY_CHOICES,
        default="INFO"
    )

    title = models.CharField(max_length=255)

    message = models.TextField()

    is_read = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    link = models.CharField(
        max_length=255,
        blank=True,
        default=""
    )

    metadata = models.JSONField(
        default=dict,
        blank=True,
    )

    class Meta:
        ordering = ["-created_at"]

    def to_dict(self):
        return {
            "id": self.id,
            "type": self.notification_type,
            "severity": self.severity,
            "title": self.title,
            "message": self.message,
            "read": self.is_read,
            "createdAt": self.created_at.isoformat(),
            "link": self.link,
            "metadata": self.metadata,
        }

    def __str__(self):
        return f"{self.title} -> {self.recipient.user.email}"


class LLMSettings(models.Model):
    BILLING_MODE_CHOICES = [
        ("platform", "Platform"),
        ("byol", "Bring Your Own LLM"),
    ]

    billing_mode = models.CharField(
        max_length=20,
        choices=BILLING_MODE_CHOICES,
        default="platform",
    )
    monthly_budget = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        default=1000,
        help_text="Monthly platform LLM budget in USD",
    )
    warning_threshold = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        default=0.9,
        help_text="Fraction of monthly budget that triggers a warning (e.g. 0.9 = 90%)",
    )
    hard_limit = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        default=1000,
        help_text="Hard spending cap in USD for the current month",
    )
    oversubscription_factor = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        default=1.5,
        help_text="Multiplier applied to per-user recommended allocation",
    )
    selected_provider = models.CharField(max_length=50, default="openai")
    selected_model = models.CharField(max_length=100, default="gpt-5.4")
    active_byol_budget = models.ForeignKey(
        "BYOLLMBudget",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    llm_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "LLM settings"

    @classmethod
    def get_settings(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def to_dict(self):
        return {
            "billingMode": self.billing_mode,
            "monthlyBudget": float(self.monthly_budget),
            "warningThreshold": float(self.warning_threshold),
            "warningThresholdPercent": float(self.warning_threshold) * 100,
            "hardLimit": float(self.hard_limit),
            "oversubscriptionFactor": float(self.oversubscription_factor),
            "selectedProvider": self.selected_provider,
            "selectedModel": self.selected_model,
            "activeByolBudgetId": self.active_byol_budget_id,
            "llmEnabled": self.llm_enabled,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }


class LLMModelPricing(models.Model):
    provider = models.CharField(max_length=50)
    model = models.CharField(max_length=100)
    prompt_price_per_1m = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        help_text="USD per 1,000,000 prompt/input tokens",
    )
    completion_price_per_1m = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        help_text="USD per 1,000,000 completion/output tokens",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["provider", "model"]
        unique_together = [["provider", "model"]]

    def to_dict(self):
        return {
            "id": self.id,
            "provider": self.provider,
            "model": self.model,
            "promptPricePer1m": float(self.prompt_price_per_1m),
            "completionPricePer1m": float(self.completion_price_per_1m),
            "isActive": self.is_active,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __str__(self):
        return f"{self.provider}/{self.model}"


class BYOLLMBudget(models.Model):
    provider = models.CharField(max_length=50)
    # Stores the Fernet-encrypted API key at rest. Never assign plaintext
    # directly; use ``set_api_key()`` / ``get_api_key()`` instead.
    api_key = models.CharField(max_length=1024, blank=True, default="")
    model = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def set_api_key(self, plaintext):
        """Encrypt and store an API key. Empty input clears the stored key."""
        from sap.services.llm.crypto import encrypt_secret

        self.api_key = encrypt_secret((plaintext or "").strip())

    def get_api_key(self):
        """Return the decrypted plaintext API key (empty string if unset)."""
        from sap.services.llm.crypto import decrypt_secret

        return decrypt_secret(self.api_key)

    def to_dict(self):
        plaintext = self.get_api_key()
        masked_key = ""
        if plaintext:
            masked_key = f"{'*' * max(0, len(plaintext) - 4)}{plaintext[-4:]}"
        return {
            "id": self.id,
            "provider": self.provider,
            "apiKey": masked_key,
            "hasApiKey": bool(plaintext),
            "model": self.model,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __str__(self):
        return f"BYOL {self.provider}/{self.model}"


class PlatformLLMBudget(models.Model):
    month = models.PositiveSmallIntegerField()
    year = models.PositiveSmallIntegerField()
    current_spend = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        default=0,
    )
    warning_notification_sent = models.BooleanField(default=False)
    limit_notification_sent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [["month", "year"]]
        ordering = ["-year", "-month"]

    def to_dict(self):
        return {
            "month": self.month,
            "year": self.year,
            "currentSpend": float(self.current_spend),
            "warningNotificationSent": self.warning_notification_sent,
            "limitNotificationSent": self.limit_notification_sent,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }

    def __str__(self):
        return f"Platform budget {self.year}-{self.month:02d}"


class UserLLMUsage(models.Model):
    user = models.ForeignKey(
        SecurityUser,
        on_delete=models.CASCADE,
        related_name="llm_usage_records",
    )
    month = models.PositiveSmallIntegerField()
    year = models.PositiveSmallIntegerField()
    prompt_tokens = models.BigIntegerField(default=0)
    completion_tokens = models.BigIntegerField(default=0)
    total_tokens = models.BigIntegerField(default=0)
    total_cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    recommended_allocation_notification_sent = models.BooleanField(default=False)
    request_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [["user", "month", "year"]]
        ordering = ["-year", "-month"]

    def to_dict(self):
        return {
            "userId": self.user_id,
            "userName": self.user.to_dict()["name"],
            "month": self.month,
            "year": self.year,
            "promptTokens": self.prompt_tokens,
            "completionTokens": self.completion_tokens,
            "totalTokens": self.total_tokens,
            "totalCost": float(self.total_cost),
            "requestCount": self.request_count,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __str__(self):
        return f"{self.user} {self.year}-{self.month:02d}"


class LLMUsage(models.Model):
    user = models.ForeignKey(
        SecurityUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="llm_requests",
    )
    provider = models.CharField(max_length=50)
    model = models.CharField(max_length=100)
    agent_name = models.CharField(max_length=100, blank=True, default="")
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    success = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["-created_at"]),
            models.Index(fields=["user", "-created_at"]),
        ]

    def to_dict(self):
        return {
            "id": self.id,
            "userId": self.user_id,
            "provider": self.provider,
            "model": self.model,
            "agentName": self.agent_name,
            "promptTokens": self.prompt_tokens,
            "completionTokens": self.completion_tokens,
            "totalTokens": self.total_tokens,
            "cost": float(self.cost),
            "success": self.success,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }

    def __str__(self):
        return f"{self.provider}/{self.model} ({self.total_tokens} tokens)"