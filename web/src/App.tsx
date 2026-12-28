import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Archive,
  Database,
  FileSpreadsheet,
  FileText,
  Landmark,
  LayoutDashboard,
  RefreshCw,
  Settings,
  ShieldAlert,
  SlidersHorizontal,
  Table2,
  Upload,
} from 'lucide-react';
import {
  buildBuiltinSampleExpenseFile,
  downloadWorkpaperBlob,
  generateBatchReport,
  getBatchAlerts,
  getBatchExpenses,
  getBatchMetadata,
  getBatchReconciliation,
  getReportCapabilities,
  getSavedBatchReport,
  listBatches,
  triggerBlobDownload,
  uploadAuditFile,
} from './api';
import { ArchiveManagerModal } from './components/ArchiveManagerModal';
import { ImportModal } from './components/ImportModal';
import { InquiryExportModal } from './components/InquiryExportModal';
import { ReauditModal } from './components/ReauditModal';
import { RulesPolicyModal } from './components/RulesPolicyModal';
import {
  OverviewSkeleton,
  ReportSkeleton,
  ReviewSkeleton,
  TablePageSkeleton,
} from './components/Skeletons';
import { LedgerPage } from './pages/LedgerPage';
import { OverviewPage } from './pages/OverviewPage';
import { ReconPage } from './pages/ReconPage';
import { ReportPage } from './pages/ReportPage';
import { ReviewPage } from './pages/ReviewPage';
import {
  DEFAULT_AUDIT_PARAMS,
} from './types';
import type {
  AlertItem,
  AuditParams,
  BatchListItem,
  BatchReportResponse,
  DirtyRecordItem,
  ExpenseRecordItem,
  NavKey,
  ReauditBatchResponse,
  ReconciliationResponse,
  ReportCapabilitiesResponse,
  ReportMode,
  ReversalPairItem,
  SkippedProcedureItem,
  UnmatchedReversalItem,
  UploadAuditResponse,
} from './types';
import { buildVoucherQueue, formatShortTimestamp } from './utils/audit';

const NAV_ITEMS: Array<{ key: NavKey; label: string; icon: typeof LayoutDashboard }> = [
  { key: 'overview', label: '概览', icon: LayoutDashboard },
  { key: 'review', label: '疑点复核', icon: ShieldAlert },
  { key: 'ledger', label: '明细账', icon: Table2 },
  { key: 'recon', label: '银企对账', icon: Landmark },
  { key: 'report', label: '审计报告', icon: FileText },
];

function getInitialNav(): NavKey {
  if (typeof window === 'undefined') return 'overview';
  const raw = new URLSearchParams(window.location.search).get('tab');
  if (raw === 'overview' || raw === 'review' || raw === 'ledger' || raw === 'recon' || raw === 'report') {
    return raw;
  }
  return 'overview';
}

export default function App() {
  const [nav, setNav] = useState<NavKey>(getInitialNav);
  const [batches, setBatches] = useState<BatchListItem[]>([]);
  const [batchId, setBatchId] = useState<number | null>(null);
  const [expenses, setExpenses] = useState<ExpenseRecordItem[]>([]);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [dirtyRecords, setDirtyRecords] = useState<DirtyRecordItem[]>([]);
  const [dirtyCount, setDirtyCount] = useState<number>(0);
  const [whitelistExemptCount, setWhitelistExemptCount] = useState<number>(0);
  const [reversalPairs, setReversalPairs] = useState<ReversalPairItem[]>([]);
  const [unmatchedReversals, setUnmatchedReversals] = useState<UnmatchedReversalItem[]>([]);
  const [skippedProcedures, setSkippedProcedures] = useState<SkippedProcedureItem[]>([]);
  const [reconciliation, setReconciliation] = useState<ReconciliationResponse | null>(null);
  const [report, setReport] = useState<BatchReportResponse | null>(null);
  const [capabilities, setCapabilities] = useState<ReportCapabilitiesResponse | null>(null);
  const [reportMode, setReportMode] = useState<ReportMode>('auto');
  const [selectedVoucherId, setSelectedVoucherId] = useState<string | null>(null);
  const [ruleFilter, setRuleFilter] = useState<string>('ALL');

  const [loadingBatch, setLoadingBatch] = useState(false);
  const [exportingWp, setExportingWp] = useState(false);
  const [generatingReport, setGeneratingReport] = useState(false);
  const [loadingSample, setLoadingSample] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [reauditOpen, setReauditOpen] = useState(false);
  const [rulesOpen, setRulesOpen] = useState(false);
  const [inquiryOpen, setInquiryOpen] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [auditParams, setAuditParams] = useState<AuditParams>({ ...DEFAULT_AUDIT_PARAMS });
  const [toast, setToast] = useState('');
  const loadSeqRef = useRef(0);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((prev) => (prev === msg ? '' : prev));
    }, 3200);
  }, []);

  const loadBatchDetail = useCallback(
    async (id: number, batchesList?: BatchListItem[]) => {
      const seq = ++loadSeqRef.current;
      setLoadingBatch(true);
      setSelectedVoucherId(null);
      try {
        const [alRes, expRes, recRes, metaRes, savedReport] = await Promise.all([
          getBatchAlerts(id),
          getBatchExpenses(id),
          getBatchReconciliation(id),
          getBatchMetadata(id),
          getSavedBatchReport(id),
        ]);
        if (seq !== loadSeqRef.current) return;
        setBatchId(id);
        setAlerts(alRes);
        setExpenses(expRes);
        setReconciliation(recRes);
        setDirtyRecords(metaRes.dirty_records || []);
        setWhitelistExemptCount(metaRes.whitelist_exempt_count ?? 0);
        setReversalPairs(metaRes.reversal_pairs || []);
        setUnmatchedReversals(metaRes.unmatched_reversals || []);
        setSkippedProcedures(metaRes.skipped_procedures || []);
        setReport(savedReport);
        const rawP = metaRes.audit_params || {};
        if (Object.keys(rawP).length > 0) {
          setAuditParams({
            splitWindowDays: Number(rawP.split_window_days ?? DEFAULT_AUDIT_PARAMS.splitWindowDays),
            splitThreshold: Number(rawP.split_threshold ?? DEFAULT_AUDIT_PARAMS.splitThreshold),
            materialityThreshold: Number(
              rawP.materiality_threshold ?? DEFAULT_AUDIT_PARAMS.materialityThreshold
            ),
            enableTimingRules: Boolean(
              rawP.enable_timing_rules ?? DEFAULT_AUDIT_PARAMS.enableTimingRules
            ),
            exemptTravelWeekend: Boolean(
              rawP.exempt_travel_weekend ?? DEFAULT_AUDIT_PARAMS.exemptTravelWeekend
            ),
            enableKeywordRules: Boolean(
              rawP.enable_keyword_rules ?? DEFAULT_AUDIT_PARAMS.enableKeywordRules
            ),
            allowReversals: Boolean(rawP.allow_reversals ?? DEFAULT_AUDIT_PARAMS.allowReversals),
            enableFuzzyVendor: Boolean(
              rawP.enable_fuzzy_vendor ?? DEFAULT_AUDIT_PARAMS.enableFuzzyVendor
            ),
            duplicateDateTolerance: Number(
              rawP.duplicate_date_tolerance ?? DEFAULT_AUDIT_PARAMS.duplicateDateTolerance
            ),
            outlierMethod: rawP.outlier_method === 'iqr' ? 'iqr' : 'log_iqr',
            minGroupSize: Number(rawP.min_group_size ?? DEFAULT_AUDIT_PARAMS.minGroupSize),
          });
        }
        const sourceList = batchesList ?? batches;
        const batchMeta = sourceList.find((b) => b.id === id);
        if (batchMeta) {
          setDirtyCount(batchMeta.dirty_rows);
        }
      } catch (err) {
        if (seq !== loadSeqRef.current) return;
        showToast(err instanceof Error ? err.message : '加载批次失败');
      } finally {
        if (seq === loadSeqRef.current) {
          setLoadingBatch(false);
        }
      }
    },
    [batches, showToast]
  );

  const refreshBatchesAndLoad = useCallback(
    async (preferredId?: number) => {
      try {
        const list = await listBatches(50);
        setBatches(list);
        const target = preferredId ?? batchId ?? list[0]?.id;
        if (target) {
          await loadBatchDetail(target, list);
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '连接后端失败');
      }
    },
    [batchId, loadBatchDetail, showToast]
  );

  useEffect(() => {
    refreshBatchesAndLoad();
    getReportCapabilities()
      .then((caps) => {
        setCapabilities(caps);
        setReportMode(caps.default_mode);
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'auto' });
  }, [nav]);

  const handleImported = async (res: UploadAuditResponse) => {
    setDirtyRecords(res.dirty_records || []);
    setDirtyCount(res.dirty_rows);
    setReversalPairs(res.reversal_pairs || []);
    setUnmatchedReversals(res.unmatched_reversals || []);
    setSkippedProcedures(res.skipped_procedures || []);
    setRuleFilter('ALL');
    setNav('overview');
    const list = await listBatches(50);
    setBatches(list);
    await loadBatchDetail(res.batch_id, list);
    showToast(`已导入批次 #${res.batch_id}`);
  };

  const handleLoadSample = async () => {
    setLoadingSample(true);
    try {
      const sampleFile = buildBuiltinSampleExpenseFile();
      const res = await uploadAuditFile(sampleFile);
      await handleImported(res);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '载入样本失败');
    } finally {
      setLoadingSample(false);
    }
  };

  const handleExportWorkpaper = async () => {
    if (!batchId) return;
    setExportingWp(true);
    try {
      const blob = await downloadWorkpaperBlob(batchId);
      triggerBlobDownload(blob, `ledger_guard_batch_${batchId}_workpaper.xlsx`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '导出底稿失败');
    } finally {
      setExportingWp(false);
    }
  };

  const handleGenerateReport = async () => {
    if (!batchId) return;
    setGeneratingReport(true);
    setNav('report');
    try {
      const res = await generateBatchReport(batchId, reportMode);
      setReport(res);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '出具报告失败');
    } finally {
      setGeneratingReport(false);
    }
  };

  const queue = useMemo(
    () => buildVoucherQueue(expenses, alerts, reconciliation),
    [expenses, alerts, reconciliation]
  );

  const jumpToVoucher = useCallback((voucherId: string) => {
    setRuleFilter('ALL');
    setSelectedVoucherId(voucherId);
    setNav('review');
  }, []);

  const jumpToRule = useCallback((ruleName: string) => {
    setRuleFilter(ruleName);
    setSelectedVoucherId(null);
    setNav('review');
  }, []);

  const handleAlertsUpdated = useCallback(
    (updated: AlertItem[]) => {
      const map = new Map(updated.map((u) => [u.id, u]));
      setAlerts((prev) => prev.map((a) => map.get(a.id) ?? a));
      listBatches(50)
        .then((list) => setBatches(list))
        .catch(() => {});
    },
    []
  );

  const handleArchivedCurrentBatch = async (archivedId: number) => {
    const list = await listBatches(50);
    setBatches(list);
    if (list.length > 0) {
      await loadBatchDetail(list[0].id, list);
    } else {
      setBatchId(null);
      setExpenses([]);
      setAlerts([]);
      setReconciliation(null);
      setReport(null);
      setDirtyRecords([]);
      setDirtyCount(0);
      setReversalPairs([]);
      setUnmatchedReversals([]);
      setSkippedProcedures([]);
    }
    showToast(`批次 #${archivedId} 已移入归档箱，可随时恢复`);
  };

  const handleRestoredBatch = async (restoredId: number) => {
    const list = await listBatches(50);
    setBatches(list);
    await loadBatchDetail(restoredId, list);
    showToast(`已恢复审计批次 #${restoredId}`);
  };

  const handleReauditCompleted = async (res: ReauditBatchResponse, nextParams: AuditParams) => {
    setAlerts(res.alerts);
    setAuditParams(nextParams);
    setWhitelistExemptCount(res.whitelist_exempt_count ?? 0);
    setReport(null);
    setRuleFilter('ALL');
    const list = await listBatches(50);
    setBatches(list);
    showToast(`已按新参数重跑批次 #${res.batch_id}，当前共 ${res.alert_count} 项疑点`);
  };

  const handleRulesRerunCompleted = async (res: ReauditBatchResponse) => {
    setAlerts(res.alerts);
    setWhitelistExemptCount(res.whitelist_exempt_count ?? 0);
    setReport(null);
    setRuleFilter('ALL');
    const list = await listBatches(50);
    setBatches(list);
    showToast(`已按最新规则重算批次 #${res.batch_id}，当前共 ${res.alert_count} 项疑点`);
  };

  const activeNavMeta = NAV_ITEMS.find((n) => n.key === nav)!;

  return (
    <div className="min-h-screen flex bg-[#F4F7FC]">
      {/* 标志性亮蓝渐变侧边栏 + 无缝反圆角切口 */}
      <aside className="lg-sidebar w-[224px] shrink-0 text-white flex flex-col sticky top-0 h-screen z-30">
        <div className="px-5 py-6 flex items-center gap-3">
          <div className="w-8 h-8 rounded-xl bg-white/18 backdrop-blur-sm border border-white/25 flex items-center justify-center text-xs font-bold tracking-tight">
            LG
          </div>
          <div className="text-[16px] font-bold tracking-tight">LedgerGuard</div>
        </div>

        <nav className="flex-1 pl-3 pr-0 py-3 space-y-1.5">
          {NAV_ITEMS.map(({ key, label, icon: Icon }) => {
            const active = nav === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setNav(key)}
                className={`lg-nav-item w-full flex items-center gap-3 px-4 py-3 text-[13.5px] transition-all text-left ${
                  active
                    ? 'lg-nav-item-active font-semibold'
                    : 'text-white/80 hover:text-white hover:bg-white/10 rounded-l-[24px]'
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span>{label}</span>
              </button>
            );
          })}
        </nav>

        <div className="px-3.5 py-5 space-y-2 border-t border-white/15">
          <button
            type="button"
            onClick={() => setImportOpen(true)}
            className="w-full h-9 px-3 rounded-xl text-xs font-semibold bg-white text-[#0057FF] hover:bg-[#EFF6FF] inline-flex items-center justify-center gap-1.5 shadow-sm transition-colors"
          >
            <Upload className="w-3.5 h-3.5" />
            导入账表
          </button>
          <button
            type="button"
            onClick={handleLoadSample}
            disabled={loadingSample}
            className="w-full h-8 px-3 rounded-xl text-xs font-medium bg-white/10 hover:bg-white/18 text-white/90 inline-flex items-center justify-center gap-1.5 transition-colors"
          >
            <Database className="w-3.5 h-3.5" />
            {loadingSample ? '载入中…' : '载入演示样本'}
          </button>
        </div>
      </aside>

      {/* 冰白主工作区 */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-[68px] px-7 bg-[#F4F7FC]/90 backdrop-blur-sm flex items-center justify-between gap-4 sticky top-0 z-20">
          <div className="flex items-center gap-4 min-w-0">
            <h1 className="text-[19px] font-bold text-[#0F172A] tracking-tight whitespace-nowrap">
              {activeNavMeta.label}
            </h1>
            {batches.length > 0 && (
              <div className="flex items-center gap-1.5 min-w-0">
                <select
                  value={batchId ?? ''}
                  onChange={(e) => {
                    const id = Number(e.target.value);
                    if (id) loadBatchDetail(id, batches);
                  }}
                  aria-label="切换历史审计批次"
                  className="h-9 max-w-[380px] pl-3 pr-7 text-xs rounded-xl bg-white text-[#0F172A] border border-[#E2E8F0] outline-none focus:border-[#0057FF] shadow-sm truncate"
                >
                  {batches.map((b) => {
                    const reviewedCount =
                      b.id === batchId
                        ? alerts.filter((a) => a.review_status !== 'PENDING').length
                        : b.reviewed_count ?? 0;
                    const shortTime = formatShortTimestamp(b.imported_at).slice(5);
                    return (
                      <option key={b.id} value={b.id}>
                        #{b.id} · {b.source_file} · {shortTime} · {reviewedCount}/{b.alert_count}
                      </option>
                    );
                  })}
                </select>
                <button
                  type="button"
                  onClick={() => refreshBatchesAndLoad(batchId ?? undefined)}
                  disabled={loadingBatch}
                  title="刷新数据"
                  className="h-9 w-9 rounded-xl bg-white border border-[#E2E8F0] text-[#475569] hover:text-[#0057FF] hover:border-[#0057FF] inline-flex items-center justify-center shadow-sm transition-colors shrink-0"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingBatch ? 'animate-spin' : ''}`} />
                </button>
                {batchId && (
                  <>
                    <button
                      type="button"
                      onClick={() => setReauditOpen(true)}
                      title="调整参数并重跑审计"
                      className="h-9 w-9 rounded-xl bg-white border border-[#E2E8F0] text-[#475569] hover:text-[#0057FF] hover:border-[#0057FF] inline-flex items-center justify-center shadow-sm transition-colors shrink-0"
                    >
                      <SlidersHorizontal className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setRulesOpen(true)}
                      title="分科目审批线、长期白名单与敏感词配置"
                      className="h-9 w-9 rounded-xl bg-white border border-[#E2E8F0] text-[#475569] hover:text-[#0057FF] hover:border-[#0057FF] inline-flex items-center justify-center shadow-sm transition-colors shrink-0"
                    >
                      <Settings className="w-3.5 h-3.5" />
                    </button>
                  </>
                )}
              </div>
            )}
            <button
              type="button"
              onClick={() => setArchiveOpen(true)}
              title="批次归档与操作留痕"
              className="h-9 w-9 rounded-xl bg-white border border-[#E2E8F0] text-[#475569] hover:text-[#0057FF] hover:border-[#0057FF] inline-flex items-center justify-center shadow-sm transition-colors shrink-0"
            >
              <Archive className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            {batchId && (
              <>
                <button
                  type="button"
                  onClick={handleExportWorkpaper}
                  disabled={exportingWp}
                  className="lg-btn-secondary h-9 px-3.5 text-xs font-medium inline-flex items-center gap-1.5 min-w-[96px] justify-center"
                >
                  <FileSpreadsheet className="w-3.5 h-3.5" />
                  {exportingWp ? '导出中…' : '导出底稿'}
                </button>
                <button
                  type="button"
                  onClick={handleGenerateReport}
                  disabled={generatingReport}
                  className="lg-btn-primary h-9 px-4 text-xs font-semibold min-w-[96px]"
                >
                  {generatingReport ? '生成中…' : '出具报告'}
                </button>
              </>
            )}
          </div>
        </header>

        <main className="flex-1 px-7 pb-8 pt-1 max-w-[1440px] w-full mx-auto">
          {!batchId && !loadingBatch ? (
            <div className="lg-card min-h-[520px] flex flex-col items-center justify-center gap-5 p-12 text-center">
              <div className="w-14 h-14 rounded-2xl bg-[#0057FF] text-white flex items-center justify-center text-lg font-bold shadow-lg shadow-blue-500/20">
                LG
              </div>
              <h2 className="text-2xl font-bold tracking-tight text-[#0F172A]">
                LedgerGuard
              </h2>
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => setImportOpen(true)}
                  className="lg-btn-primary h-10 px-6 text-sm font-semibold min-w-[124px]"
                >
                  导入账表
                </button>
                <button
                  type="button"
                  onClick={handleLoadSample}
                  disabled={loadingSample}
                  className="lg-btn-secondary h-10 px-6 text-sm font-medium min-w-[124px]"
                >
                  {loadingSample ? '载入中…' : '载入演示样本'}
                </button>
              </div>
              <div className="text-xs text-[#94A3B8] tracking-wider">
                XLSX · XLS · CSV · TSV · HTML
              </div>
            </div>
          ) : loadingBatch ? (
            nav === 'overview' ? (
              <OverviewSkeleton />
            ) : nav === 'review' ? (
              <ReviewSkeleton />
            ) : nav === 'report' ? (
              <ReportSkeleton />
            ) : (
              <TablePageSkeleton />
            )
          ) : nav === 'overview' ? (
            <OverviewPage
              expenses={expenses}
              alerts={alerts}
              queue={queue}
              dirtyCount={dirtyCount}
              reversalPairCount={reversalPairs.length}
              whitelistExemptCount={whitelistExemptCount}
              skippedProcedures={skippedProcedures}
              onSelectVoucher={jumpToVoucher}
              onJumpToRule={jumpToRule}
            />
          ) : nav === 'review' ? (
            <ReviewPage
              batchId={batchId!}
              queue={queue}
              expenses={expenses}
              dirtyRecords={dirtyRecords}
              reversalPairs={reversalPairs}
              unmatchedReversals={unmatchedReversals}
              selectedVoucherId={selectedVoucherId}
              initialRuleFilter={ruleFilter}
              onRuleFilterChange={setRuleFilter}
              onSelectVoucher={setSelectedVoucherId}
              onAlertsUpdated={handleAlertsUpdated}
              onOpenRules={() => setRulesOpen(true)}
              onOpenInquiryExport={() => setInquiryOpen(true)}
              onToast={showToast}
            />
          ) : nav === 'ledger' ? (
            <LedgerPage
              batchId={batchId!}
              expenses={expenses}
              queue={queue}
              onSelectVoucher={jumpToVoucher}
            />
          ) : nav === 'recon' ? (
            <ReconPage
              batchId={batchId!}
              reconciliation={reconciliation}
              onUpdated={setReconciliation}
              onSelectVoucher={jumpToVoucher}
              onToast={showToast}
            />
          ) : generatingReport ? (
            <ReportSkeleton />
          ) : (
            <ReportPage
              batchId={batchId!}
              report={report}
              alertsAll={alerts}
              generating={generatingReport}
              reportMode={reportMode}
              capabilities={capabilities}
              onReportModeChange={setReportMode}
              onGenerate={handleGenerateReport}
              onSelectVoucher={jumpToVoucher}
              onToast={showToast}
            />
          )}
        </main>
      </div>

      <ImportModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={handleImported}
      />

      <ReauditModal
        open={reauditOpen}
        batchId={batchId}
        initialParams={auditParams}
        onClose={() => setReauditOpen(false)}
        onCompleted={handleReauditCompleted}
      />

      <RulesPolicyModal
        open={rulesOpen}
        batchId={batchId}
        onClose={() => setRulesOpen(false)}
        onRerunCompleted={handleRulesRerunCompleted}
        onToast={showToast}
      />

      <InquiryExportModal
        open={inquiryOpen}
        batchId={batchId}
        onClose={() => setInquiryOpen(false)}
        onToast={showToast}
      />

      <ArchiveManagerModal
        open={archiveOpen}
        currentBatch={batches.find((b) => b.id === batchId) ?? null}
        onClose={() => setArchiveOpen(false)}
        onArchivedCurrent={handleArchivedCurrentBatch}
        onRestoredBatch={handleRestoredBatch}
        onToast={showToast}
      />

      {toast && (
        <div className="fixed bottom-6 right-6 z-50 bg-[#0F172A] text-white px-4 py-2.5 rounded-xl text-xs shadow-xl">
          {toast}
        </div>
      )}
    </div>
  );
}
