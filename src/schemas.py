"""FastAPI 响应数据契约（v0.3）：使用 Pydantic BaseModel。

规范说明：
- 所有返回给前端/调用方的金额字段统一使用精确字符串（如 "19.99"），严禁退回 float。
- FastAPI 会基于这些模型自动生成 Swagger /docs 文档中的 Schemas。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """健康检查响应。"""

    status: str = Field(..., examples=["ok"])
    version: str = Field(..., examples=["0.3.0"])


class DirtyRecordItem(BaseModel):
    """清洗阶段拦截的单条脏数据明细。"""

    row_number: int
    voucher_id: str
    reasons: list[str]


class VendorHistorySummary(BaseModel):
    """往来单位跨历史批次“确认为发现”统计。"""

    vendor_name: str
    normalized_vendor: str = ""
    prior_confirmed_count: int = 0
    prior_batch_count: int = 0
    latest_batch_id: int | None = None


class AlertItem(BaseModel):
    """落库后的单条审计告警明细（含人工复核留痕字段）。"""

    id: int
    batch_id: int
    rule_name: str
    summary: str
    details: dict[str, Any]
    created_at: str
    review_status: str = "PENDING"
    reviewer: str = ""
    review_comment: str = ""
    reviewed_at: str = ""
    vendor_history: VendorHistorySummary | None = None


class AlertReviewRequest(BaseModel):
    """人工复核告警处置请求。"""

    review_status: Literal["PENDING", "CONFIRMED", "FALSE_POSITIVE"]
    reviewer: str = ""
    review_comment: str = ""


class AlertReviewResponse(AlertItem):
    """人工复核更新后的告警响应。"""


class ReversalPairItem(BaseModel):
    """红字冲销 1 对 1 自动配对记录。"""

    original_voucher_id: str
    original_row_number: int
    original_date: str
    reversal_voucher_id: str
    reversal_row_number: int
    reversal_date: str
    department: str
    vendor: str
    amount: str


class UnmatchedReversalItem(BaseModel):
    """未找到对应原单的红字冲销 / 退款记录。"""

    voucher_id: str
    row_number: int
    expense_date: str
    department: str
    vendor: str
    amount: str
    note: str = ""


class SkippedProcedureItem(BaseModel):
    """因缺少对应列而自动跳过的审计程序说明。"""

    procedure: str
    reason: str


class TableReconciliationInfo(BaseModel):
    """原表合计行 vs 解析明细汇总试算核对结果。"""

    source_total: str = ""
    parsed_total: str = "0.00"
    diff_amount: str = ""
    summary_row_count: int = 0


class UploadAuditResponse(BaseModel):
    """上传 CSV/Excel 并完成排查入库后的响应。"""

    batch_id: int
    source_file: str
    total_rows: int
    clean_rows: int
    dirty_rows: int
    alert_count: int
    dirty_records: list[DirtyRecordItem]
    alerts: list[AlertItem]
    reversal_pairs: list[ReversalPairItem] = Field(default_factory=list)
    unmatched_reversals: list[UnmatchedReversalItem] = Field(default_factory=list)
    active_procedures: list[str] = Field(default_factory=list)
    skipped_procedures: list[SkippedProcedureItem] = Field(default_factory=list)
    table_reconciliation: TableReconciliationInfo | None = None
    whitelist_exempt_count: int = 0


class IngestTemplateItem(BaseModel):
    """已保存的导入表头映射模板。"""

    id: int
    template_name: str
    file_kind: str
    header_signature: str
    mapping: dict[str, str]
    header_row_index: int = 0
    created_at: str


class IngestTemplatesResponse(BaseModel):
    """导入映射模板列表响应。"""

    templates: list[IngestTemplateItem]


class BatchListItem(BaseModel):
    """历史审计批次列表项（供前端下拉选择器使用）。"""

    id: int
    source_file: str
    imported_at: str
    total_rows: int
    clean_rows: int
    dirty_rows: int
    alert_count: int
    reviewed_count: int
    is_archived: bool = False
    archived_at: str = ""
    archive_reason: str = ""


class BatchListResponse(BaseModel):
    """历史审计批次列表响应。"""

    batches: list[BatchListItem]


class BatchAlertsResponse(BaseModel):
    """按批次查询告警列表的响应。"""

    batch_id: int
    alert_count: int
    alerts: list[AlertItem]


class DepartmentSummaryItem(BaseModel):
    """单个部门的费用聚合汇总（金额保持精确字符串与整数分）。"""

    department: str
    expense_count: int
    total_amount_cents: int
    total_amount: str = Field(..., description="精确到分的元金额字符串，例如 '70038.86'")


class BatchSummaryResponse(BaseModel):
    """按批次查询各部门费用汇总的响应。"""

    batch_id: int
    departments: list[DepartmentSummaryItem]
    whitelist_exempt_count: int = 0


class EvidenceRef(BaseModel):
    """单条告警对应的确定性溯源证据引用。"""

    rule_name: str
    summary: str
    voucher_ids: list[str]
    row_numbers: list[int]


class ReportVerification(BaseModel):
    """大模型简报后置确定性事实核查护栏结果（v3.4）。"""

    status: str = Field(..., description="PASSED / CORRECTED / FLAGGED / SKIPPED")
    attempts: int = 1
    checked_vouchers_count: int = 0
    checked_rows_count: int = 0
    checked_amounts_count: int = 0
    issues: list[str] = Field(default_factory=list)
    initial_issues: list[str] = Field(default_factory=list)


class AuditReportFinding(BaseModel):
    """四大标准内部审计报告中的单条归并控制缺陷发现（Finding）。"""

    finding_id: str
    category_key: str
    title: str
    rating: str
    score: int
    control_area: str
    alert_ids: list[int] = Field(default_factory=list)
    group_count: int = 0
    voucher_count: int = 0
    voucher_ids: list[str] = Field(default_factory=list)
    sample_ratio_pct: str = "0.0%"
    total_finding_amount: str = "0.00"
    observation_rows: list[dict[str, Any]] = Field(default_factory=list)
    review_counts: dict[str, int] = Field(default_factory=dict)
    criteria: str = ""
    cause: str = ""
    effect: str = ""
    recommendation: str = ""
    owner: str = ""
    due_date: str = ""


class AuditActionItem(BaseModel):
    """管理层整改行动计划单行。"""

    finding_id: str
    rating: str
    title: str
    action: str
    owner: str
    due_date: str


class StructuredAuditReport(BaseModel):
    """PwC / KPMG 四大标准结构化内部审计报告（v3.6）。"""

    report_no: str
    batch_id: int
    source_file: str
    executive_summary: dict[str, Any] = Field(default_factory=dict)
    management_summary: str = ""
    findings: list[AuditReportFinding] = Field(default_factory=list)
    action_plan: list[AuditActionItem] = Field(default_factory=list)
    positive_observations: list[str] = Field(default_factory=list)
    scope_and_limitations: str = ""


class BatchReportResponse(BaseModel):
    """大模型生成的批次风险简报响应（含不可篡改的溯源证据清单、确定性护栏核验与四大结构化报告）。"""

    batch_id: int
    source_file: str
    model: str
    alert_count: int
    report_markdown: str
    evidence_refs: list[EvidenceRef]
    generated_at: str
    verification: ReportVerification | None = None
    structured_report: StructuredAuditReport | None = None
    report_mode_used: str = "cloud_masked"
    sanitized_entities_count: int = 0


class ExpenseRecordItem(BaseModel):
    """单条合法入库的原始费用流水记录。"""

    row_number: int
    voucher_id: str
    expense_date: str
    department: str
    category: str
    vendor: str
    amount_cents: int
    amount: str = Field(..., description="精确到分的元金额字符串")
    note: str


class BatchExpensesResponse(BaseModel):
    """按批次查询原始合法流水明细的响应。"""

    batch_id: int
    expense_count: int
    expenses: list[ExpenseRecordItem]


class ReconciliationSummary(BaseModel):
    """银企对账汇总与财务勾稽恒等式结果（金额均为精确字符串）。"""

    book_total: str = Field(..., description="账面合法报销总额")
    bank_total: str = Field(..., description="银行流水实付总额")
    net_diff: str = Field(..., description="账银净差额（book_total - bank_total）")
    matched_count: int
    matched_amount: str
    mismatch_count: int
    book_only_count: int
    book_only_amount: str
    bank_only_count: int
    bank_only_amount: str
    match_rate: float
    is_balanced: bool
    dirty_bank_rows: int = 0
    consolidated_group_count: int = 0
    split_payment_group_count: int = 0
    fee_adjusted_count: int = 0
    tax_adjusted_count: int = 0


class ReconciliationItem(BaseModel):
    """单条银企对账核对明细（经原生 SQL LEFT JOIN 关联）。"""

    id: int
    match_status: str
    voucher_id: str | None = None
    expense_date: str | None = None
    department: str | None = None
    vendor: str | None = None
    bank_tx_id: str | None = None
    tx_date: str | None = None
    counterparty: str | None = None
    ref_voucher_id: str | None = None
    book_amount: str
    bank_amount: str
    diff_amount: str
    match_note: str


class ReconciliationResponse(BaseModel):
    """银企对账完整响应（含汇总统计与逐条明细）。"""

    batch_id: int
    summary: ReconciliationSummary
    items: list[ReconciliationItem]


class BatchMetadataResponse(BaseModel):
    """批次持久化元数据响应（刷新/切换批次不丢失）。"""

    batch_id: int
    dirty_records: list[DirtyRecordItem] = Field(default_factory=list)
    reversal_pairs: list[ReversalPairItem] = Field(default_factory=list)
    unmatched_reversals: list[UnmatchedReversalItem] = Field(default_factory=list)
    skipped_procedures: list[SkippedProcedureItem] = Field(default_factory=list)
    audit_params: dict[str, Any] = Field(default_factory=dict)
    whitelist_exempt_count: int = 0


class DeleteBatchResponse(BaseModel):
    """删除批次响应。"""

    deleted: bool
    batch_id: int


class BatchArchiveRequest(BaseModel):
    """软归档或恢复历史批次请求。"""

    operator: str = ""
    reason: str = ""


class BatchArchiveResponse(BaseModel):
    """软归档或恢复历史批次响应。"""

    batch_id: int
    is_archived: bool
    archived_at: str = ""
    archived_by: str = ""
    archive_reason: str = ""


class BatchAuditLogItem(BaseModel):
    """批次生命周期不可变留痕记录。"""

    id: int
    batch_id: int
    source_file: str
    action: str
    operator: str
    reason: str
    created_at: str


class BatchAuditLogsResponse(BaseModel):
    """批次操作留痕列表响应。"""

    logs: list[BatchAuditLogItem]


class ReauditBatchRequest(BaseModel):
    """对已入库批次原地按新参数重新执行审计程序的请求。"""

    split_window_days: int = 3
    materiality_threshold: str = "500"
    enable_timing_rules: bool = True
    enable_keyword_rules: bool = True
    enable_fuzzy_vendor: bool = True
    duplicate_date_tolerance: int = 1
    outlier_method: str = "log_iqr"
    min_group_size: int = 5
    split_threshold: str = "5000"
    exempt_travel_weekend: bool = False
    enable_near_threshold: bool = True
    near_threshold_min_count: int = 2


class ReauditBatchResponse(BaseModel):
    """原地重审响应。"""

    batch_id: int
    alert_count: int
    alerts: list[AlertItem]
    audit_params: dict[str, Any] = Field(default_factory=dict)
    whitelist_exempt_count: int = 0


class ReportModeOption(BaseModel):
    key: str
    label: str
    available: bool
    description: str


class ReportCapabilitiesResponse(BaseModel):
    default_mode: str
    offline_available: bool
    cloud_masked_available: bool
    local_llm_available: bool
    modes: list[ReportModeOption]


class CategoryThresholdItem(BaseModel):
    category: str
    threshold_cents: int
    threshold: str
    updated_at: str


class CategoryThresholdUpsertRequest(BaseModel):
    category: str
    threshold: str


class CategoryThresholdsResponse(BaseModel):
    items: list[CategoryThresholdItem]


class VendorWhitelistItem(BaseModel):
    id: int
    vendor_name: str
    normalized_vendor: str
    reason: str = ""
    added_by: str = ""
    created_at: str


class VendorWhitelistCreateRequest(BaseModel):
    vendor_name: str
    reason: str = ""
    added_by: str = ""


class VendorWhitelistResponse(BaseModel):
    items: list[VendorWhitelistItem]


class CustomKeywordItem(BaseModel):
    id: int
    keyword: str
    risk_level: str
    note: str = ""
    created_at: str


class CustomKeywordCreateRequest(BaseModel):
    keyword: str
    risk_level: Literal["中风险", "高风险"] = "中风险"
    note: str = ""


class CustomKeywordsResponse(BaseModel):
    items: list[CustomKeywordItem]


class InquiryDepartmentItem(BaseModel):
    department: str
    voucher_count: int
    total_amount: str
    high_risk_count: int


class InquiryDepartmentsResponse(BaseModel):
    batch_id: int
    departments: list[InquiryDepartmentItem]


class ReviewLogItem(BaseModel):
    id: int
    alert_id: int | None
    batch_id: int
    voucher_id: str
    old_status: str
    new_status: str
    reviewer: str
    comment: str
    created_at: str


class AlertReviewLogsResponse(BaseModel):
    alert_id: int
    logs: list[ReviewLogItem]
