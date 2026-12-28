export type NavKey = 'overview' | 'review' | 'ledger' | 'recon' | 'report';

export type ReviewStatus = 'PENDING' | 'CONFIRMED' | 'FALSE_POSITIVE';

export interface AuditParams {
  splitWindowDays: number;
  splitThreshold: number;
  materialityThreshold: number;
  enableTimingRules: boolean;
  exemptTravelWeekend: boolean;
  enableKeywordRules: boolean;
  allowReversals: boolean;
  enableFuzzyVendor: boolean;
  duplicateDateTolerance: number;
  outlierMethod: 'log_iqr' | 'iqr';
  minGroupSize: number;
}

export const DEFAULT_AUDIT_PARAMS: AuditParams = {
  splitWindowDays: 3,
  splitThreshold: 5000,
  materialityThreshold: 500,
  enableTimingRules: true,
  exemptTravelWeekend: true,
  enableKeywordRules: true,
  allowReversals: true,
  enableFuzzyVendor: true,
  duplicateDateTolerance: 1,
  outlierMethod: 'log_iqr',
  minGroupSize: 10,
};

export interface BatchListItem {
  id: number;
  source_file: string;
  imported_at: string;
  total_rows: number;
  clean_rows: number;
  dirty_rows: number;
  alert_count: number;
  reviewed_count: number;
  is_archived?: boolean;
  archived_at?: string;
  archive_reason?: string;
}

export interface BatchArchiveResponse {
  batch_id: number;
  is_archived: boolean;
  archived_at: string;
  archived_by: string;
  archive_reason: string;
}

export interface BatchAuditLogItem {
  id: number;
  batch_id: number;
  source_file: string;
  action: 'IMPORT' | 'ARCHIVE' | 'RESTORE' | 'DELETE' | string;
  operator: string;
  reason: string;
  created_at: string;
}

export interface DirtyRecordItem {
  row_number: number;
  voucher_id: string;
  reasons: string[];
}

export type ReportMode = 'auto' | 'offline' | 'cloud_masked' | 'local_llm';

export interface VendorHistorySummary {
  vendor_name: string;
  normalized_vendor: string;
  prior_confirmed_count: number;
  prior_batch_count: number;
  latest_batch_id: number | null;
}

export interface AlertItem {
  id: number;
  batch_id: number;
  rule_name: string;
  summary: string;
  details: Record<string, unknown>;
  created_at: string;
  review_status: ReviewStatus;
  reviewer: string;
  review_comment: string;
  reviewed_at: string;
  vendor_history?: VendorHistorySummary | null;
}

export interface DepartmentSummaryItem {
  department: string;
  expense_count: number;
  total_amount_cents: number;
  total_amount: string;
}

export interface ExpenseRecordItem {
  id?: number;
  row_number: number;
  voucher_id: string;
  expense_date: string;
  department: string;
  category: string;
  vendor: string;
  amount: string;
  amount_cents?: number;
  note: string;
}

export interface ReversalPairItem {
  original_voucher_id: string;
  original_row_number: number;
  original_date: string;
  reversal_voucher_id: string;
  reversal_row_number: number;
  reversal_date: string;
  department: string;
  vendor: string;
  amount: string;
}

export interface UnmatchedReversalItem {
  voucher_id: string;
  row_number: number;
  expense_date: string;
  department: string;
  vendor: string;
  amount: string;
  note: string;
}

export interface SkippedProcedureItem {
  procedure: string;
  reason: string;
}

export interface TableReconciliationInfo {
  source_total: string;
  parsed_total: string;
  diff_amount: string;
  summary_row_count: number;
}

export interface UploadAuditResponse {
  batch_id: number;
  source_file: string;
  total_rows: number;
  clean_rows: number;
  dirty_rows: number;
  alert_count: number;
  dirty_records: DirtyRecordItem[];
  alerts: AlertItem[];
  reversal_pairs: ReversalPairItem[];
  unmatched_reversals: UnmatchedReversalItem[];
  active_procedures: string[];
  skipped_procedures: SkippedProcedureItem[];
  table_reconciliation: TableReconciliationInfo | null;
  whitelist_exempt_count?: number;
}

export interface BatchMetadataResponse {
  batch_id: number;
  dirty_records: DirtyRecordItem[];
  reversal_pairs: ReversalPairItem[];
  unmatched_reversals: UnmatchedReversalItem[];
  skipped_procedures: SkippedProcedureItem[];
  audit_params: Record<string, unknown>;
  whitelist_exempt_count?: number;
}

export interface ReauditBatchResponse {
  batch_id: number;
  alert_count: number;
  alerts: AlertItem[];
  audit_params: Record<string, unknown>;
  whitelist_exempt_count?: number;
}

export interface ReportModeOption {
  key: 'offline' | 'cloud_masked' | 'local_llm';
  label: string;
  available: boolean;
  description: string;
}

export interface ReportCapabilitiesResponse {
  default_mode: 'offline' | 'cloud_masked' | 'local_llm';
  offline_available: boolean;
  cloud_masked_available: boolean;
  local_llm_available: boolean;
  modes: ReportModeOption[];
}

export interface CategoryThresholdItem {
  category: string;
  threshold_cents: number;
  threshold: string;
  updated_at: string;
}

export interface VendorWhitelistItem {
  id: number;
  vendor_name: string;
  normalized_vendor: string;
  reason: string;
  added_by: string;
  created_at: string;
}

export interface CustomKeywordItem {
  id: number;
  keyword: string;
  risk_level: '中风险' | '高风险';
  note: string;
  created_at: string;
}

export interface InquiryDepartmentItem {
  department: string;
  voucher_count: number;
  total_amount: string;
  high_risk_count: number;
}

export interface ReviewLogItem {
  id: number;
  alert_id: number | null;
  batch_id: number;
  voucher_id: string;
  old_status: ReviewStatus;
  new_status: ReviewStatus;
  reviewer: string;
  comment: string;
  created_at: string;
}

export interface ReconciliationSummary {
  book_total: string;
  bank_total: string;
  net_diff: string;
  matched_count: number;
  matched_amount: string;
  mismatch_count: number;
  book_only_count: number;
  book_only_amount: string;
  bank_only_count: number;
  bank_only_amount: string;
  match_rate: number;
  is_balanced: boolean;
  dirty_bank_rows: number;
  consolidated_group_count: number;
  split_payment_group_count?: number;
  fee_adjusted_count: number;
  tax_adjusted_count?: number;
}

export interface ReconciliationItem {
  id: number;
  match_status: 'MATCHED' | 'AMOUNT_MISMATCH' | 'BOOK_ONLY' | 'BANK_ONLY';
  voucher_id: string | null;
  expense_date: string | null;
  department: string | null;
  vendor: string | null;
  bank_tx_id: string | null;
  tx_date: string | null;
  counterparty: string | null;
  ref_voucher_id: string | null;
  book_amount: string;
  bank_amount: string;
  diff_amount: string;
  match_note: string;
}

export interface ReconciliationResponse {
  batch_id: number;
  summary: ReconciliationSummary;
  items: ReconciliationItem[];
}

export interface EvidenceRef {
  rule_name: string;
  summary: string;
  voucher_ids: string[];
  row_numbers: number[];
}

export interface ReportVerification {
  status: 'PASSED' | 'CORRECTED' | 'FLAGGED' | 'SKIPPED' | string;
  attempts: number;
  checked_vouchers_count: number;
  checked_rows_count: number;
  checked_amounts_count: number;
  issues: string[];
  initial_issues: string[];
}

export interface AuditReportFinding {
  finding_id: string;
  category_key: string;
  title: string;
  rating: 'Critical' | 'High' | 'Medium' | 'Low' | string;
  score: number;
  control_area: string;
  alert_ids: number[];
  group_count: number;
  voucher_count: number;
  voucher_ids?: string[];
  sample_ratio_pct: string;
  total_finding_amount: string;
  criteria: string;
  cause: string;
  effect: string;
  recommendation: string;
  owner: string;
  due_date: string;
  observation_rows: Array<Record<string, unknown>>;
}

export interface AuditActionItem {
  finding_id: string;
  rating: string;
  title: string;
  action: string;
  owner: string;
  due_date: string;
}

export interface StructuredAuditReport {
  report_no: string;
  batch_id: number;
  source_file: string;
  executive_summary: {
    report_no: string;
    total_rows: number;
    clean_rows: number;
    dirty_rows: number;
    clean_rate_pct: string;
    legal_total_amount: string;
    dedup_risk_amount: string;
    risk_exposure_ratio: string;
    flagged_voucher_count: number;
    rating_counts: {
      critical: number;
      high: number;
      medium: number;
      low: number;
    };
    total_score: number;
    overall_rating: string;
    overall_rating_en: string;
  };
  management_summary: string;
  findings: AuditReportFinding[];
  action_plan: AuditActionItem[];
  positive_observations: string[];
  scope_and_limitations: string;
}

export interface BatchReportResponse {
  batch_id: number;
  source_file: string;
  model: string;
  alert_count: number;
  report_markdown: string;
  evidence_refs: EvidenceRef[];
  generated_at: string;
  verification: ReportVerification | null;
  structured_report: StructuredAuditReport | null;
  report_mode_used?: string;
  sanitized_entities_count?: number;
}

export interface IngestSheetInfo {
  name: string;
  row_count: number;
  has_merged_cells: boolean;
  recommended: boolean;
}

export interface IngestInspectResponse {
  filename: string;
  file_kind: 'expense' | 'bank';
  detected_format: string;
  sheets: IngestSheetInfo[];
  selected_sheet: string;
  header_row_index: number;
  header_signature: string;
  headers: string[];
  preview_rows: string[][];
  mapping_suggestions: Record<string, { source_col: string; confidence: 'HIGH' | 'MEDIUM' | 'LOW' | 'NONE'; reason: string }>;
  matched_template: { id: number; template_name: string } | null;
  summary_rows: Array<{ row_number: number; label: string; raw_text: string; amount: string }>;
  table_reconciliation: TableReconciliationInfo;
  active_procedures: string[];
  skipped_procedures: SkippedProcedureItem[];
}

export interface VoucherQueueItem {
  voucher_id: string;
  risk_score: number;
  risk_level: 'HIGH' | 'MEDIUM';
  amount_cents: number;
  amount_str: string;
  department: string;
  category: string;
  vendor: string;
  expense_date: string;
  row_number: number | string;
  note: string;
  rules_hit: string[];
  rule_labels: string[];
  alerts: AlertItem[];
  review_status: ReviewStatus;
  recon_item: ReconciliationItem | null;
  explain_tags: string[];
  vendors_involved: string[];
}
