import { DEFAULT_AUDIT_PARAMS } from './types';
import type {
  AlertItem,
  AuditParams,
  BatchArchiveResponse,
  BatchAuditLogItem,
  BatchListItem,
  BatchMetadataResponse,
  BatchReportResponse,
  CategoryThresholdItem,
  CustomKeywordItem,
  DepartmentSummaryItem,
  ExpenseRecordItem,
  IngestInspectResponse,
  InquiryDepartmentItem,
  ReauditBatchResponse,
  ReconciliationResponse,
  ReportCapabilitiesResponse,
  ReportMode,
  ReviewLogItem,
  ReviewStatus,
  UploadAuditResponse,
  VendorHistorySummary,
  VendorWhitelistItem,
} from './types';

const _defaultBase =
  typeof window !== 'undefined' &&
  (window.location.port === '5173' || window.location.port === '4173')
    ? 'http://127.0.0.1:8000'
    : '';

export const API_BASE_URL = (import.meta.env.VITE_API_URL || _defaultBase).replace(/\/$/, '');

export class ApiError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, init);
  } catch {
    throw new ApiError('无法连接后端服务，请确认 FastAPI 服务已启动。');
  }
  if (!res.ok) {
    let detail = `请求失败（HTTP ${res.status}）`;
    try {
      const payload = (await res.json()) as { detail?: string };
      if (payload?.detail) detail = String(payload.detail);
    } catch {
      // ignore non-json error body
    }
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

export async function listBatches(
  limit = 50,
  includeArchived = false
): Promise<BatchListItem[]> {
  const q = new URLSearchParams({
    limit: String(limit),
    include_archived: String(includeArchived),
  });
  const data = await requestJson<{ batches: BatchListItem[] }>(
    `/api/v1/batches?${q.toString()}`
  );
  return data.batches;
}

export async function archiveBatch(
  batchId: number,
  operator = '',
  reason = ''
): Promise<BatchArchiveResponse> {
  return requestJson<BatchArchiveResponse>(`/api/v1/batches/${batchId}/archive`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ operator, reason }),
  });
}

export async function restoreBatch(
  batchId: number,
  operator = '',
  reason = ''
): Promise<BatchArchiveResponse> {
  return requestJson<BatchArchiveResponse>(`/api/v1/batches/${batchId}/restore`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ operator, reason }),
  });
}

export async function listBatchAuditLogs(
  limit = 100
): Promise<BatchAuditLogItem[]> {
  const data = await requestJson<{ logs: BatchAuditLogItem[] }>(
    `/api/v1/audit-logs/batches?limit=${limit}`
  );
  return data.logs;
}

export async function getBatchSummary(
  batchId: number
): Promise<DepartmentSummaryItem[]> {
  const data = await requestJson<{ departments: DepartmentSummaryItem[] }>(
    `/api/v1/batches/${batchId}/summary`
  );
  return data.departments;
}

export async function getBatchAlerts(batchId: number): Promise<AlertItem[]> {
  const data = await requestJson<{ alerts: AlertItem[] }>(
    `/api/v1/batches/${batchId}/alerts`
  );
  return data.alerts;
}

export async function getBatchExpenses(
  batchId: number
): Promise<ExpenseRecordItem[]> {
  const data = await requestJson<{ expenses: ExpenseRecordItem[] }>(
    `/api/v1/batches/${batchId}/expenses`
  );
  return data.expenses;
}

export async function getBatchReconciliation(
  batchId: number
): Promise<ReconciliationResponse | null> {
  try {
    return await requestJson<ReconciliationResponse>(
      `/api/v1/batches/${batchId}/reconciliation`
    );
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

export async function getBatchMetadata(batchId: number): Promise<BatchMetadataResponse> {
  return requestJson<BatchMetadataResponse>(`/api/v1/batches/${batchId}/metadata`);
}

export async function getSavedBatchReport(
  batchId: number
): Promise<BatchReportResponse | null> {
  try {
    return await requestJson<BatchReportResponse>(`/api/v1/batches/${batchId}/report`);
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

export async function deleteBatch(batchId: number): Promise<{ deleted: boolean; batch_id: number }> {
  return requestJson<{ deleted: boolean; batch_id: number }>(
    `/api/v1/batches/${batchId}`,
    { method: 'DELETE' }
  );
}

export async function reauditBatch(
  batchId: number,
  auditParams: AuditParams
): Promise<ReauditBatchResponse> {
  return requestJson<ReauditBatchResponse>(`/api/v1/batches/${batchId}/reaudit`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      split_window_days: auditParams.splitWindowDays,
      materiality_threshold: String(auditParams.materialityThreshold),
      enable_timing_rules: auditParams.enableTimingRules,
      enable_keyword_rules: auditParams.enableKeywordRules,
      enable_fuzzy_vendor: auditParams.enableFuzzyVendor,
      duplicate_date_tolerance: auditParams.duplicateDateTolerance,
      outlier_method: auditParams.outlierMethod,
      min_group_size: auditParams.minGroupSize,
      split_threshold: String(auditParams.splitThreshold),
      exempt_travel_weekend: auditParams.exemptTravelWeekend,
    }),
  });
}

export async function uploadAuditFile(
  file: File,
  auditParams: AuditParams = DEFAULT_AUDIT_PARAMS
): Promise<UploadAuditResponse> {
  const params = new URLSearchParams({
    split_window_days: String(auditParams.splitWindowDays),
    split_threshold: String(auditParams.splitThreshold),
    materiality_threshold: String(auditParams.materialityThreshold),
    enable_timing_rules: String(auditParams.enableTimingRules),
    exempt_travel_weekend: String(auditParams.exemptTravelWeekend),
    enable_keyword_rules: String(auditParams.enableKeywordRules),
    allow_reversals: String(auditParams.allowReversals),
    enable_fuzzy_vendor: String(auditParams.enableFuzzyVendor),
    duplicate_date_tolerance: String(auditParams.duplicateDateTolerance),
    outlier_method: auditParams.outlierMethod,
    min_group_size: String(auditParams.minGroupSize),
  });
  const form = new FormData();
  form.append('file', file);
  return requestJson<UploadAuditResponse>(
    `/api/v1/audit/upload?${params.toString()}`,
    { method: 'POST', body: form }
  );
}

export async function inspectIngestFile(
  file: File,
  fileKind: 'expense' | 'bank' = 'expense',
  sheetName?: string,
  headerRowIndex?: number
): Promise<IngestInspectResponse> {
  const params = new URLSearchParams({ file_kind: fileKind });
  if (sheetName) params.set('sheet_name', sheetName);
  if (headerRowIndex !== undefined)
    params.set('header_row_index', String(headerRowIndex));
  const form = new FormData();
  form.append('file', file);
  return requestJson<IngestInspectResponse>(
    `/api/v1/ingest/inspect?${params.toString()}`,
    { method: 'POST', body: form }
  );
}

export async function commitIngestFile(options: {
  file: File;
  sheetName: string;
  headerRowIndex: number;
  columnMapping: Record<string, string>;
  saveTemplateName?: string;
  auditParams?: AuditParams;
}): Promise<UploadAuditResponse> {
  const ap = options.auditParams || DEFAULT_AUDIT_PARAMS;
  const form = new FormData();
  form.append('file', options.file);
  form.append('sheet_name', options.sheetName);
  form.append('header_row_index', String(options.headerRowIndex));
  form.append('column_mapping_json', JSON.stringify(options.columnMapping));
  form.append('save_template_name', options.saveTemplateName || '');
  form.append('split_window_days', String(ap.splitWindowDays));
  form.append('split_threshold', String(ap.splitThreshold));
  form.append('materiality_threshold', String(ap.materialityThreshold));
  form.append('enable_timing_rules', String(ap.enableTimingRules));
  form.append('exempt_travel_weekend', String(ap.exemptTravelWeekend));
  form.append('enable_keyword_rules', String(ap.enableKeywordRules));
  form.append('allow_reversals', String(ap.allowReversals));
  form.append('enable_fuzzy_vendor', String(ap.enableFuzzyVendor));
  form.append('duplicate_date_tolerance', String(ap.duplicateDateTolerance));
  form.append('outlier_method', ap.outlierMethod);
  form.append('min_group_size', String(ap.minGroupSize));
  return requestJson<UploadAuditResponse>('/api/v1/ingest/commit', {
    method: 'POST',
    body: form,
  });
}

export async function updateAlertReview(
  alertId: number,
  reviewStatus: ReviewStatus,
  reviewer: string,
  reviewComment: string
): Promise<AlertItem> {
  return requestJson<AlertItem>(`/api/v1/alerts/${alertId}/review`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      review_status: reviewStatus,
      reviewer,
      review_comment: reviewComment,
    }),
  });
}

export async function uploadBankReconciliation(
  batchId: number,
  file: File,
  opts: {
    dateToleranceDays: number;
    enableConsolidatedMatching: boolean;
    feeToleranceYuan: string;
    enableFuzzyCounterparty: boolean;
    enableTaxRateMatching?: boolean;
    enableSplitPaymentMatching?: boolean;
  }
): Promise<ReconciliationResponse> {
  const params = new URLSearchParams({
    date_tolerance_days: String(opts.dateToleranceDays),
    enable_consolidated_matching: String(opts.enableConsolidatedMatching),
    fee_tolerance_yuan: opts.feeToleranceYuan,
    enable_fuzzy_counterparty: String(opts.enableFuzzyCounterparty),
    enable_tax_rate_matching: String(Boolean(opts.enableTaxRateMatching)),
    enable_split_payment_matching: String(Boolean(opts.enableSplitPaymentMatching)),
  });
  const form = new FormData();
  form.append('file', file);
  return requestJson<ReconciliationResponse>(
    `/api/v1/batches/${batchId}/reconcile?${params.toString()}`,
    { method: 'POST', body: form }
  );
}

export async function generateBatchReport(
  batchId: number,
  reportMode: ReportMode = 'auto'
): Promise<BatchReportResponse> {
  const q = new URLSearchParams({ report_mode: reportMode });
  return requestJson<BatchReportResponse>(
    `/api/v1/batches/${batchId}/report?${q.toString()}`,
    { method: 'POST' }
  );
}

export async function getReportCapabilities(): Promise<ReportCapabilitiesResponse> {
  return requestJson<ReportCapabilitiesResponse>('/api/v1/reports/capabilities');
}

export async function listCategoryThresholds(): Promise<CategoryThresholdItem[]> {
  const res = await requestJson<{ items: CategoryThresholdItem[] }>(
    '/api/v1/rules/category-thresholds'
  );
  return res.items;
}

export async function upsertCategoryThreshold(
  category: string,
  threshold: string
): Promise<CategoryThresholdItem> {
  return requestJson<CategoryThresholdItem>('/api/v1/rules/category-thresholds', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ category, threshold }),
  });
}

export async function deleteCategoryThreshold(category: string): Promise<void> {
  const q = new URLSearchParams({ category });
  await requestJson(`/api/v1/rules/category-thresholds?${q.toString()}`, {
    method: 'DELETE',
  });
}

export async function listVendorWhitelist(): Promise<VendorWhitelistItem[]> {
  const res = await requestJson<{ items: VendorWhitelistItem[] }>('/api/v1/rules/whitelist');
  return res.items;
}

export async function addVendorWhitelist(
  vendorName: string,
  reason = '',
  addedBy = ''
): Promise<VendorWhitelistItem> {
  return requestJson<VendorWhitelistItem>('/api/v1/rules/whitelist', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      vendor_name: vendorName,
      reason,
      added_by: addedBy,
    }),
  });
}

export async function deleteVendorWhitelist(id: number): Promise<void> {
  await requestJson(`/api/v1/rules/whitelist/${id}`, { method: 'DELETE' });
}

export async function listCustomKeywords(): Promise<CustomKeywordItem[]> {
  const res = await requestJson<{ items: CustomKeywordItem[] }>('/api/v1/rules/keywords');
  return res.items;
}

export async function addCustomKeyword(
  keyword: string,
  riskLevel: '中风险' | '高风险',
  note = ''
): Promise<CustomKeywordItem> {
  return requestJson<CustomKeywordItem>('/api/v1/rules/keywords', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ keyword, risk_level: riskLevel, note }),
  });
}

export async function deleteCustomKeyword(id: number): Promise<void> {
  await requestJson(`/api/v1/rules/keywords/${id}`, { method: 'DELETE' });
}

export async function rerunBatchRules(batchId: number): Promise<ReauditBatchResponse> {
  return requestJson<ReauditBatchResponse>(`/api/v1/batches/${batchId}/rerun-rules`, {
    method: 'POST',
  });
}

export async function getInquiryDepartments(
  batchId: number,
  includeExcluded = false
): Promise<InquiryDepartmentItem[]> {
  const q = new URLSearchParams({ include_excluded: String(includeExcluded) });
  const res = await requestJson<{ departments: InquiryDepartmentItem[] }>(
    `/api/v1/batches/${batchId}/inquiries/departments?${q.toString()}`
  );
  return res.departments;
}

export async function downloadInquiriesBlob(
  batchId: number,
  department?: string,
  includeExcluded = false
): Promise<Blob> {
  const q = new URLSearchParams({ include_excluded: String(includeExcluded) });
  if (department && department !== 'ALL') q.set('department', department);
  const res = await fetch(
    `${API_BASE_URL}/api/v1/batches/${batchId}/inquiries/export?${q.toString()}`
  );
  if (!res.ok) throw new ApiError(`导出问询单失败（HTTP ${res.status}）`, res.status);
  return await res.blob();
}

export async function getAlertReviewLogs(alertId: number): Promise<ReviewLogItem[]> {
  const res = await requestJson<{ logs: ReviewLogItem[] }>(`/api/v1/alerts/${alertId}/logs`);
  return res.logs;
}

export async function getVendorHistory(
  vendorName: string,
  excludeBatchId?: number
): Promise<VendorHistorySummary> {
  const q = new URLSearchParams({ vendor_name: vendorName });
  if (excludeBatchId !== undefined) q.set('exclude_batch_id', String(excludeBatchId));
  return requestJson<VendorHistorySummary>(`/api/v1/vendors/history?${q.toString()}`);
}

export async function downloadWorkpaperBlob(batchId: number): Promise<Blob> {
  const res = await fetch(`${API_BASE_URL}/api/v1/batches/${batchId}/workpaper`);
  if (!res.ok) throw new ApiError(`导出底稿失败（HTTP ${res.status}）`, res.status);
  return await res.blob();
}

export async function exportReportDocxBlob(
  payload: Record<string, unknown>
): Promise<Blob> {
  const res = await fetch(`${API_BASE_URL}/api/v1/reports/export-docx`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new ApiError(`导出 Word 失败（HTTP ${res.status}）`, res.status);
  return await res.blob();
}

export function buildBuiltinSampleExpenseFile(): File {
  const rows = [
    'voucher_id,expense_date,department,category,vendor,amount,note',
    'S2026-0001,2026-03-02,销售部,差旅住宿,携程商旅,1280.00,客户拜访住宿',
    'S2026-0002,2026-03-02,销售部,差旅住宿,携程商旅,1280.00,重复提报住宿费',
    'S2026-0003,2026-03-04,研发部,云服务费,阿里云计算,2600.00,算力资源采购1',
    'S2026-0004,2026-03-06,研发部,云服务费,阿里云计算,2700.00,算力资源采购2',
    'S2026-0005,2026-03-08,行政部,办公用品,得力办公,360.50,打印纸及耗材',
    'S2026-0006,2026-03-09,市场部,团队餐饮,西贝莜面村,850.00,项目复盘聚餐',
    'S2026-0007,2026-03-10,市场部,团队餐饮,西贝莜面村,920.00,部门例会餐费',
    'S2026-0008,2026-03-11,市场部,团队餐饮,绿洲餐饮,890.00,客户招待餐费',
    'S2026-0009,2026-03-12,市场部,团队餐饮,西贝莜面村,910.00,培训午餐',
    'S2026-0010,2026-03-13,市场部,团队餐饮,绿洲餐饮,860.00,日常团建餐费',
    'S2026-0011,2026-03-16,市场部,团队餐饮,西贝莜面村,940.00,季度会议用餐',
    'S2026-0012,2026-03-17,市场部,团队餐饮,绿洲餐饮,880.00,供应商沟通餐',
    'S2026-0013,2026-03-18,市场部,团队餐饮,西贝莜面村,900.00,活动筹备用餐',
    'S2026-0014,2026-03-19,市场部,团队餐饮,绿洲餐饮,915.00,团队聚餐',
    'S2026-0015,2026-03-20,市场部,团队餐饮,西贝莜面村,28600.00,大型发布会餐饮',
    'S2026-0016,2026-03-21,财务部,办公用品,得力办公,680.00,无票暂估入账',
    'S2026-0017,2026-03-31,销售部,业务招待,尊享会所,4200.00,月末集中报销',
    'S2026-0018,2026-03-22,行政部,快递物流,顺丰速运,,金额缺失样本',
  ].join('\n');
  return new File(['\uFEFF' + rows], 'sample_expenses_demo.csv', {
    type: 'text/csv',
  });
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
