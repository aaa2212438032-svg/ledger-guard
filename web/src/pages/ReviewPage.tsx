import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, FileDown, FileText, History, Settings2 } from 'lucide-react';
import { AmountText } from '../components/AmountText';
import {
  addVendorWhitelist,
  getAlertReviewLogs,
  getVendorHistory,
  updateAlertReview,
} from '../api';
import type {
  AlertItem,
  DirtyRecordItem,
  ExpenseRecordItem,
  ReversalPairItem,
  ReviewLogItem,
  ReviewStatus,
  UnmatchedReversalItem,
  VendorHistorySummary,
  VoucherQueueItem,
} from '../types';
import { PaginationBar } from '../components/PaginationBar';
import { formatShortTimestamp, getRuleMeta, yuanToCents } from '../utils/audit';

const QUICK_PHRASES = [
  '已核对原始发票及审批单，属合理支出',
  '疑似重复列支，待财务核查付款状态',
  '缺少合同或验收附件，退回补充资料',
];

const STATUS_LABEL_MAP: Record<ReviewStatus, string> = {
  PENDING: '待复核',
  CONFIRMED: '确认为发现',
  FALSE_POSITIVE: '已排除',
};

const REVIEWER_STORAGE_KEY = 'lg_last_reviewer';
const LEGACY_REVIEWER_STORAGE_KEY = 'ledgerguard_last_reviewer';

export function ReviewPage({
  batchId,
  queue,
  expenses,
  dirtyRecords,
  reversalPairs,
  unmatchedReversals,
  selectedVoucherId,
  initialRuleFilter = 'ALL',
  onRuleFilterChange,
  onSelectVoucher,
  onAlertsUpdated,
  onOpenRules,
  onOpenInquiryExport,
  onToast,
}: {
  batchId: number;
  queue: VoucherQueueItem[];
  expenses: ExpenseRecordItem[];
  dirtyRecords: DirtyRecordItem[];
  reversalPairs: ReversalPairItem[];
  unmatchedReversals: UnmatchedReversalItem[];
  selectedVoucherId: string | null;
  initialRuleFilter?: string;
  onRuleFilterChange?: (rule: string) => void;
  onSelectVoucher: (voucherId: string) => void;
  onAlertsUpdated: (updated: AlertItem[]) => void;
  onOpenRules: () => void;
  onOpenInquiryExport: () => void;
  onToast: (msg: string) => void;
}) {
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'PENDING' | 'HIGH' | 'CONFIRMED' | 'FALSE_POSITIVE'>('ALL');
  const [ruleFilter, setRuleFilter] = useState<string>(initialRuleFilter || 'ALL');
  const [keyword, setKeyword] = useState('');
  const [checkedIds, setCheckedIds] = useState<Set<string>>(new Set());
  const [detailTab, setDetailTab] = useState<'review' | 'vendor' | 'preview' | 'logs'>('review');
  const [reviewer, setReviewer] = useState(
    () => localStorage.getItem(REVIEWER_STORAGE_KEY) || localStorage.getItem(LEGACY_REVIEWER_STORAGE_KEY) || ''
  );
  const [comment, setComment] = useState('');
  const [decision, setDecision] = useState<ReviewStatus>('CONFIRMED');
  const [addToWhitelist, setAddToWhitelist] = useState(false);
  const [saving, setSaving] = useState(false);
  const [batchSaving, setBatchSaving] = useState(false);
  const [showExtras, setShowExtras] = useState(false);
  const [reviewLogs, setReviewLogs] = useState<ReviewLogItem[]>([]);
  const [loadingLogs, setLoadingLogs] = useState(false);
  const [vendorHistory, setVendorHistory] = useState<VendorHistorySummary | null>(null);
  const [queuePage, setQueuePage] = useState(1);
  const [vendorPage, setVendorPage] = useState(1);
  const QUEUE_PAGE_SIZE = 50;
  const VENDOR_PAGE_SIZE = 50;

  useEffect(() => {
    setRuleFilter(initialRuleFilter || 'ALL');
  }, [initialRuleFilter]);

  // 切换批次或规则重算后清空旧勾选项，防止误批量操作
  useEffect(() => {
    setCheckedIds(new Set());
    setQueuePage(1);
  }, [batchId]);

  useEffect(() => {
    const validIds = new Set(queue.map((q) => q.voucher_id));
    setCheckedIds((prev) => {
      let changed = false;
      const next = new Set<string>();
      for (const id of prev) {
        if (validIds.has(id)) next.add(id);
        else changed = true;
      }
      return changed ? next : prev;
    });
  }, [queue]);

  useEffect(() => {
    setQueuePage(1);
  }, [statusFilter, ruleFilter, keyword]);

  const handleRuleFilterChange = (nextRule: string) => {
    setRuleFilter(nextRule);
    onRuleFilterChange?.(nextRule);
  };

  const ruleOptions = useMemo(() => {
    const names = new Set<string>();
    for (const q of queue) {
      for (const a of q.alerts) {
        if (a.rule_name) names.add(a.rule_name);
      }
    }
    return Array.from(names).map((name) => ({
      name,
      label: getRuleMeta(name).label,
    }));
  }, [queue]);

  const filtered = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    return queue.filter((item) => {
      if (statusFilter === 'PENDING' && item.review_status !== 'PENDING') return false;
      if (statusFilter === 'HIGH' && item.risk_level !== 'HIGH') return false;
      if (statusFilter === 'CONFIRMED' && item.review_status !== 'CONFIRMED') return false;
      if (statusFilter === 'FALSE_POSITIVE' && item.review_status !== 'FALSE_POSITIVE') return false;
      if (ruleFilter !== 'ALL' && !item.alerts.some((a) => a.rule_name === ruleFilter)) return false;
      if (q) {
        const hay = `${item.voucher_id} ${item.vendor} ${item.department} ${item.note}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [queue, statusFilter, ruleFilter, keyword]);

  const current = useMemo(() => {
    if (!filtered.length) return null;
    if (selectedVoucherId) {
      const hit = filtered.find((f) => f.voucher_id === selectedVoucherId);
      if (hit) return hit;
    }
    return filtered.find((f) => f.review_status === 'PENDING') || filtered[0];
  }, [filtered, selectedVoucherId]);

  useEffect(() => {
    setVendorPage(1);
    if (current) {
      const firstAlert = current.alerts[0];
      setDecision(firstAlert?.review_status === 'PENDING' ? 'CONFIRMED' : firstAlert?.review_status || 'CONFIRMED');
      setComment(firstAlert?.review_comment || '');
      setAddToWhitelist(false);
      if (firstAlert?.reviewer) {
        setReviewer(firstAlert.reviewer);
      } else {
        const saved = localStorage.getItem(REVIEWER_STORAGE_KEY) || localStorage.getItem(LEGACY_REVIEWER_STORAGE_KEY) || '';
        if (saved) setReviewer(saved);
      }
      const embeddedHist = firstAlert?.vendor_history;
      if (embeddedHist) {
        setVendorHistory(embeddedHist);
      } else if (current.vendor) {
        getVendorHistory(current.vendor, batchId)
          .then((h) => setVendorHistory(h))
          .catch(() => setVendorHistory(null));
      } else {
        setVendorHistory(null);
      }
    } else {
      setVendorHistory(null);
    }
  }, [current?.voucher_id, batchId]);

  const loadCurrentLogs = async () => {
    if (!current) {
      setReviewLogs([]);
      return;
    }
    setLoadingLogs(true);
    try {
      const all = await Promise.all(current.alerts.map((a) => getAlertReviewLogs(a.id)));
      const merged = all.flat().sort((a, b) => a.id - b.id);
      setReviewLogs(merged);
    } catch {
      setReviewLogs([]);
    } finally {
      setLoadingLogs(false);
    }
  };

  useEffect(() => {
    if (detailTab === 'logs') {
      loadCurrentLogs();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detailTab, current?.voucher_id]);

  // 键盘 J / K 及方向键切换上下行
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (!filtered.length || !current) return;
      const idx = filtered.findIndex((x) => x.voucher_id === current.voucher_id);
      if (e.key === 'j' || e.key === 'J' || e.key === 'ArrowDown') {
        if (e.key === 'ArrowDown') e.preventDefault();
        const next = filtered[Math.min(filtered.length - 1, idx + 1)];
        if (next) onSelectVoucher(next.voucher_id);
      } else if (e.key === 'k' || e.key === 'K' || e.key === 'ArrowUp') {
        if (e.key === 'ArrowUp') e.preventDefault();
        const prev = filtered[Math.max(0, idx - 1)];
        if (prev) onSelectVoucher(prev.voucher_id);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [filtered, current, onSelectVoucher]);

  const sameVendorRows = useMemo(() => {
    if (!current) return [];
    const targetSet = new Set(current.vendors_involved.map((v) => v.trim().toLowerCase()));
    return expenses.filter((e) => targetSet.has(e.vendor.trim().toLowerCase()));
  }, [current, expenses]);

  const pagedQueue = useMemo(() => {
    const start = (queuePage - 1) * QUEUE_PAGE_SIZE;
    return filtered.slice(start, start + QUEUE_PAGE_SIZE);
  }, [filtered, queuePage]);

  const pagedVendorRows = useMemo(() => {
    const start = (vendorPage - 1) * VENDOR_PAGE_SIZE;
    return sameVendorRows.slice(start, start + VENDOR_PAGE_SIZE);
  }, [sameVendorRows, vendorPage]);

  const selectedCents = useMemo(() => {
    return queue
      .filter((q) => checkedIds.has(q.voucher_id))
      .reduce((s, q) => s + q.amount_cents, 0);
  }, [queue, checkedIds]);

  const toggleCheck = (vid: string) => {
    setCheckedIds((prev) => {
      const next = new Set(prev);
      if (next.has(vid)) next.delete(vid);
      else next.add(vid);
      return next;
    });
  };

  const handleSave = async () => {
    if (!current) return;
    setSaving(true);
    try {
      const cleanReviewer = reviewer.trim();
      const updated = await Promise.all(
        current.alerts.map((a) => updateAlertReview(a.id, decision, cleanReviewer, comment.trim()))
      );
      if (cleanReviewer) localStorage.setItem(REVIEWER_STORAGE_KEY, cleanReviewer);
      let whitelistErrorMsg = '';
      if (decision === 'FALSE_POSITIVE' && addToWhitelist && current.vendor) {
        try {
          await addVendorWhitelist(
            current.vendor,
            comment.trim() || '复核排除同步加入长期白名单',
            cleanReviewer
          );
          setAddToWhitelist(false);
        } catch (wlErr) {
          whitelistErrorMsg = wlErr instanceof Error ? wlErr.message : '加入白名单失败';
        }
      }
      onAlertsUpdated(updated);
      if (detailTab === 'logs') {
        await loadCurrentLogs();
      }

      const updatedIds = new Set(updated.map((u) => u.id));
      const nextPending = filtered.find(
        (it) =>
          it.voucher_id !== current.voucher_id &&
          it.alerts.some((al) => al.review_status === 'PENDING' && !updatedIds.has(al.id))
      );
      if (whitelistErrorMsg) {
        onToast(`复核结论已保存，但加入白名单失败：${whitelistErrorMsg}`);
      } else if (nextPending) {
        onSelectVoucher(nextPending.voucher_id);
        onToast('复核已保存，已切至下一项待复核');
      } else {
        onToast('当前筛选范围内已全部复核');
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleBatchUpdate = async (targetStatus: 'FALSE_POSITIVE' | 'CONFIRMED') => {
    const targets = queue.filter((q) => checkedIds.has(q.voucher_id));
    if (!targets.length) return;
    setBatchSaving(true);
    try {
      const cleanReviewer = reviewer.trim();
      if (cleanReviewer) localStorage.setItem(REVIEWER_STORAGE_KEY, cleanReviewer);
      const batchNote = targetStatus === 'FALSE_POSITIVE' ? '批量核实排除' : '批量确认为发现';
      const allAlerts = targets.flatMap((t) => t.alerts);
      const updated = await Promise.all(
        allAlerts.map((a) => updateAlertReview(a.id, targetStatus, cleanReviewer, batchNote))
      );
      onAlertsUpdated(updated);
      setCheckedIds(new Set());
      onToast(
        targetStatus === 'FALSE_POSITIVE'
          ? `已批量排除 ${targets.length} 张凭证`
          : `已批量确认 ${targets.length} 张凭证为发现`
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : '批量操作失败');
    } finally {
      setBatchSaving(false);
    }
  };

  const renderStatusText = (st: ReviewStatus) => {
    if (st === 'CONFIRMED') {
      return (
        <span className="inline-block px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FEF2F2] text-[#DC2626] whitespace-nowrap">
          确认为发现
        </span>
      );
    }
    if (st === 'FALSE_POSITIVE') {
      return <span className="text-xs text-[#94A3B8] whitespace-nowrap">已排除</span>;
    }
    return (
      <span className="inline-block px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FFFBEB] text-[#D97706] whitespace-nowrap">
        待复核
      </span>
    );
  };

  return (
    <div className="space-y-4 pb-16">
      <div className="flex items-center justify-end gap-2">
        <button
          type="button"
          onClick={onOpenRules}
          className="lg-btn-secondary h-8 px-3 text-xs font-medium inline-flex items-center gap-1.5 min-w-[96px] justify-center"
        >
          <Settings2 className="w-3.5 h-3.5" />
          规则配置
        </button>
        <button
          type="button"
          onClick={onOpenInquiryExport}
          className="lg-btn-secondary h-8 px-3 text-xs font-medium inline-flex items-center gap-1.5 min-w-[108px] justify-center"
        >
          <FileDown className="w-3.5 h-3.5" />
          导出问询单
        </button>
      </div>

      <div className="grid grid-cols-12 gap-5 items-start">
        {/* 左侧队列（无左彩条，整行可点，复选框 stopPropagation） */}
        <div className="lg-card col-span-5 overflow-hidden">
          <div className="p-3.5 border-b border-[#E2E8F0] space-y-2">
            <input
              type="text"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="搜索凭证号、往来单位、摘要"
              className="w-full h-9 px-3 text-xs border border-[#E2E8F0] rounded-lg bg-[#F8FAFC] outline-none focus:bg-white focus:border-[#0057FF]"
            />
            <div className="flex gap-2">
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as typeof statusFilter)}
                className="flex-1 h-8 px-2 text-xs border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
              >
                <option value="ALL">全部状态</option>
                <option value="PENDING">待复核</option>
                <option value="HIGH">重点风险</option>
                <option value="CONFIRMED">确认为发现</option>
                <option value="FALSE_POSITIVE">已排除</option>
              </select>
              <select
                value={ruleFilter}
                onChange={(e) => handleRuleFilterChange(e.target.value)}
                className="flex-1 h-8 px-2 text-xs border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
              >
                <option value="ALL">全部规则</option>
                {ruleOptions.map((opt) => (
                  <option key={opt.name} value={opt.name}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="max-h-[600px] overflow-y-auto">
            {filtered.length === 0 ? (
              <div className="py-12 text-center text-sm text-[#64748B]">无匹配疑点</div>
            ) : (
              <table className="w-full text-xs border-collapse">
                <thead className="bg-[#F8FAFC] sticky top-0 text-[#64748B]">
                  <tr className="border-b border-[#E2E8F0]">
                    <th className="w-9 px-3 py-2.5 text-left">
                      <input
                        type="checkbox"
                        checked={filtered.length > 0 && filtered.every((f) => checkedIds.has(f.voucher_id))}
                        onChange={(e) => {
                          if (e.target.checked) {
                            setCheckedIds(new Set(filtered.map((f) => f.voucher_id)));
                          } else {
                            setCheckedIds(new Set());
                          }
                        }}
                        className="accent-[#0057FF]"
                      />
                    </th>
                    <th className="px-2 py-2.5 text-left font-medium">凭证号</th>
                    <th className="px-2 py-2.5 text-left font-medium">状态</th>
                    <th className="px-3 py-2.5 text-right font-medium">金额</th>
                  </tr>
                </thead>
                <tbody>
                  {pagedQueue.map((item) => {
                    const isActive = current?.voucher_id === item.voucher_id;
                    return (
                      <tr
                        key={item.voucher_id}
                        onClick={() => onSelectVoucher(item.voucher_id)}
                        className={`h-[48px] border-b border-[#F1F5F9] last:border-0 cursor-pointer transition-colors ${
                          isActive ? 'bg-[#EFF6FF]' : 'hover:bg-[#F8FAFC]'
                        }`}
                      >
                        <td
                          className="px-3"
                          onClick={(e) => {
                            e.stopPropagation();
                            toggleCheck(item.voucher_id);
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={checkedIds.has(item.voucher_id)}
                            onChange={() => {}}
                            className="accent-[#0057FF]"
                          />
                        </td>
                        <td className="px-2">
                          <div
                            className={`font-mono font-medium tabular-nums ${
                              isActive ? 'text-[#0057FF]' : 'text-[#0F172A]'
                            }`}
                          >
                            {item.voucher_id}
                          </div>
                          <div className="text-[11px] text-[#64748B] truncate max-w-[140px]">
                            {item.vendor}
                          </div>
                        </td>
                        <td className="px-2">{renderStatusText(item.review_status)}</td>
                        <td className="px-3 text-right whitespace-nowrap">
                          <AmountText cents={item.amount_cents} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
          {filtered.length > QUEUE_PAGE_SIZE && (
            <PaginationBar
              total={filtered.length}
              page={queuePage}
              pageSize={QUEUE_PAGE_SIZE}
              onPageChange={setQueuePage}
            />
          )}
        </div>

        {/* 右侧详情面板（行内页签切换，绝不弹窗套弹窗） */}
        <div className="lg-card col-span-7 p-6">
          {!current ? (
            <div className="py-20 text-center text-sm text-[#64748B]">
              在左侧选择一条疑点记录进行复核
            </div>
          ) : (
            <div className="space-y-5">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="flex items-center gap-2.5 flex-wrap">
                    <span className="font-mono text-lg font-semibold text-[#0F172A] tabular-nums">
                      {current.voucher_id}
                    </span>
                    {current.risk_level === 'HIGH' ? (
                      <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FEF2F2] text-[#DC2626]">
                        高风险
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FFFBEB] text-[#D97706]">
                        中风险
                      </span>
                    )}
                    {renderStatusText(current.review_status)}
                  </div>
                  <div className="text-xs text-[#64748B] mt-1.5 tabular-nums">
                    第 {current.row_number} 行 · {current.expense_date} · {current.department} · {current.category} · {current.vendor}
                  </div>
                  {vendorHistory && vendorHistory.prior_confirmed_count > 0 && (
                    <div className="mt-2 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#FFFBEB] text-[#B45309] text-[11px] tabular-nums">
                      <History className="w-3.5 h-3.5 shrink-0" />
                      该往来单位在历史 {vendorHistory.prior_batch_count} 个批次中曾被确认为发现 {vendorHistory.prior_confirmed_count} 次
                    </div>
                  )}
                </div>
                <AmountText cents={current.amount_cents} large />
              </div>

              <div className="flex gap-6 border-b border-[#E2E8F0] text-sm">
                {[
                  { key: 'review', label: '核查与复核' },
                  { key: 'vendor', label: `同单位明细（${sameVendorRows.length}）` },
                  { key: 'preview', label: '单据预览' },
                  { key: 'logs', label: '复核留痕' },
                ].map((tab) => (
                  <button
                    key={tab.key}
                    type="button"
                    onClick={() => setDetailTab(tab.key as typeof detailTab)}
                    className={`pb-2.5 -mb-px border-b-2 transition-colors text-[13px] ${
                      detailTab === tab.key
                        ? 'border-[#0057FF] text-[#0057FF] font-semibold'
                        : 'border-transparent text-[#64748B] hover:text-[#0F172A]'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              {detailTab === 'review' && (
                <div className="space-y-4">
                  {current.explain_tags.length > 0 && (
                    <div className="flex flex-wrap gap-2">
                      {current.explain_tags.map((tag) => (
                        <span
                          key={tag}
                          className="text-xs text-[#475569] bg-[#F1F5F9] px-2.5 py-1 rounded-full"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="divide-y divide-[#F1F5F9] border border-[#E2E8F0] rounded-xl overflow-hidden">
                    {current.alerts.map((al) => {
                      const meta = getRuleMeta(al.rule_name);
                      return (
                        <div key={al.id} className="px-4 py-3 text-sm bg-white">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-[#0F172A]">{meta.label}</span>
                            {al.reviewed_at && (
                              <span className="text-xs text-[#94A3B8] tabular-nums">
                                {al.reviewer ? `${al.reviewer} · ` : ''}
                                {formatShortTimestamp(al.reviewed_at)}
                              </span>
                            )}
                          </div>
                          <div className="text-xs text-[#64748B] mt-1 leading-relaxed">
                            {al.summary}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {current.recon_item && (
                    <div className="px-4 py-2.5 bg-[#EFF6FF] rounded-xl text-xs flex items-center justify-between gap-3">
                      <span className="text-[#1E40AF]">
                        银企对账：{current.recon_item.match_note}
                      </span>
                      <span className="font-mono text-[#0057FF] tabular-nums shrink-0">
                        {current.recon_item.bank_tx_id || '无银行流水'}
                      </span>
                    </div>
                  )}

                  <div className="pt-2 space-y-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[11px] text-[#94A3B8]">常用短语</span>
                      {QUICK_PHRASES.map((phrase, idx) => (
                        <button
                          key={phrase}
                          type="button"
                          onClick={() => setComment(phrase)}
                          className="lg-btn-secondary px-2.5 py-1 text-xs rounded-full"
                          title={phrase}
                        >
                          {['核对无误', '疑似重复', '附件缺失'][idx]}
                        </button>
                      ))}
                    </div>

                    <div className="grid grid-cols-2 gap-3">
                      <div>
                        <label className="block text-xs text-[#64748B] mb-1">复核结论</label>
                        <select
                          value={decision}
                          onChange={(e) => setDecision(e.target.value as ReviewStatus)}
                          className="w-full h-9 px-2.5 text-sm border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
                        >
                          <option value="CONFIRMED">确认为发现</option>
                          <option value="FALSE_POSITIVE">已排除</option>
                          <option value="PENDING">待复核</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-xs text-[#64748B] mb-1">复核人</label>
                        <input
                          type="text"
                          value={reviewer}
                          onChange={(e) => setReviewer(e.target.value)}
                          placeholder="输入姓名（自动记住）"
                          className="w-full h-9 px-2.5 text-sm border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
                        />
                      </div>
                    </div>

                    <div>
                      <label className="block text-xs text-[#64748B] mb-1">核查说明</label>
                      <textarea
                        rows={2}
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                        placeholder="填写核查依据或处理说明"
                        className="w-full p-2.5 text-sm border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] resize-none outline-none focus:border-[#0057FF]"
                      />
                    </div>

                    {decision === 'FALSE_POSITIVE' && current.vendor && (
                      <label className="flex items-center gap-2 text-xs text-[#475569] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={addToWhitelist}
                          onChange={(e) => setAddToWhitelist(e.target.checked)}
                          className="accent-[#0057FF] w-4 h-4"
                        />
                        同步将该往来单位（{current.vendor}）加入长期白名单（后续不再提示）
                      </label>
                    )}

                    <div className="flex items-center justify-between pt-1">
                      <span className="text-[11px] text-[#94A3B8]">
                        快捷键：J / K 或方向键上下切换
                      </span>
                      <button
                        type="button"
                        onClick={handleSave}
                        disabled={saving}
                        className="lg-btn-primary h-9 px-5 text-sm font-medium min-w-[128px]"
                      >
                        {saving ? '保存中…' : '保存并下一项'}
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {detailTab === 'vendor' && (
                <div className="border border-[#E2E8F0] rounded-xl overflow-x-auto max-h-[380px]">
                  <table className="w-full text-xs border-collapse">
                    <thead className="bg-[#F8FAFC] sticky top-0 text-[#64748B]">
                      <tr className="border-b border-[#E2E8F0]">
                        <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">日期</th>
                        <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">凭证号</th>
                        <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">类别</th>
                        <th className="px-3 py-2.5 text-left font-medium">摘要</th>
                        <th className="px-3 py-2.5 text-right font-medium whitespace-nowrap">金额</th>
                      </tr>
                    </thead>
                    <tbody>
                      {pagedVendorRows.map((row) => (
                        <tr
                          key={`${row.voucher_id}-${row.row_number}`}
                          className={`h-[40px] border-b border-[#F1F5F9] last:border-0 ${
                            row.voucher_id === current.voucher_id ? 'bg-[#EFF6FF]' : ''
                          }`}
                        >
                          <td className="px-3 tabular-nums text-[#64748B] whitespace-nowrap">
                            {row.expense_date}
                          </td>
                          <td className="px-3 font-mono text-[#0F172A] whitespace-nowrap">
                            {row.voucher_id}
                          </td>
                          <td className="px-3 text-[#64748B] whitespace-nowrap">{row.category}</td>
                          <td className="px-3 text-[#64748B] max-w-[180px] truncate">{row.note}</td>
                          <td className="px-3 text-right whitespace-nowrap">
                            <AmountText cents={row.amount_cents ?? yuanToCents(row.amount)} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {detailTab === 'vendor' && sameVendorRows.length > VENDOR_PAGE_SIZE && (
                <PaginationBar
                  total={sameVendorRows.length}
                  page={vendorPage}
                  pageSize={VENDOR_PAGE_SIZE}
                  onPageChange={setVendorPage}
                />
              )}

              {detailTab === 'preview' && (
                <div
                  className="w-full border border-[#E2E8F0] rounded-xl bg-[#F8FAFC] flex flex-col items-center justify-center p-8 text-center"
                  style={{ aspectRatio: '16 / 10' }}
                >
                  <FileText className="w-9 h-9 text-[#94A3B8] mb-3" />
                  <div className="text-sm font-semibold text-[#0F172A] mb-1">
                    电子凭单摘要 · {current.voucher_id}
                  </div>
                  <div className="grid grid-cols-2 gap-x-8 gap-y-2 text-xs text-[#475569] mt-4 text-left tabular-nums">
                    <span>发生日期：{current.expense_date}</span>
                    <span>行号：第 {current.row_number} 行</span>
                    <span>部门：{current.department}</span>
                    <span>类别：{current.category}</span>
                    <span>往来单位：{current.vendor}</span>
                    <span>金额：{current.amount_str}</span>
                  </div>
                  {current.note && (
                    <div className="mt-4 text-xs text-[#64748B] max-w-md">
                      摘要：{current.note}
                    </div>
                  )}
                </div>
              )}

              {detailTab === 'logs' && (
                <div className="border border-[#E2E8F0] rounded-xl p-4 max-h-[380px] overflow-y-auto">
                  {loadingLogs ? (
                    <div className="py-10 text-center text-xs text-[#94A3B8]">加载复核留痕中…</div>
                  ) : reviewLogs.length === 0 ? (
                    <div className="py-10 text-center text-xs text-[#94A3B8]">
                      暂无复核变更记录（保存复核后自动追加不可变留痕）
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {reviewLogs.map((log) => (
                        <div
                          key={log.id}
                          className="px-3.5 py-2.5 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0] text-xs space-y-1"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-[#0F172A]">
                              {STATUS_LABEL_MAP[log.old_status] || log.old_status} →{' '}
                              <span className="text-[#0057FF]">
                                {STATUS_LABEL_MAP[log.new_status] || log.new_status}
                              </span>
                            </span>
                            <span className="text-[#94A3B8] tabular-nums">
                              {log.reviewer ? `${log.reviewer} · ` : ''}
                              {formatShortTimestamp(log.created_at)}
                            </span>
                          </div>
                          {log.comment && (
                            <div className="text-[#475569] leading-relaxed">{log.comment}</div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* 底部折叠：完整性剔除与红字冲销配对 / 未配对 */}
      {(dirtyRecords.length > 0 || reversalPairs.length > 0 || unmatchedReversals.length > 0) && (
        <div className="lg-card overflow-hidden">
          <button
            type="button"
            onClick={() => setShowExtras((v) => !v)}
            className="w-full flex items-center justify-between px-5 py-3.5 text-sm font-medium text-[#0F172A] hover:bg-[#F8FAFC]"
          >
            <span>
              数据剔除（{dirtyRecords.length}）与红字冲销对冲（已配对 {reversalPairs.length} / 未配对 {unmatchedReversals.length}）
            </span>
            {showExtras ? <ChevronDown className="w-4 h-4 text-[#64748B]" /> : <ChevronRight className="w-4 h-4 text-[#64748B]" />}
          </button>
          {showExtras && (
            <div className="px-5 pb-5 border-t border-[#E2E8F0] space-y-4 pt-4 text-xs">
              {dirtyRecords.length > 0 && (
                <div>
                  <div className="font-medium text-[#475569] mb-2">完整性剔除记录</div>
                  <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                    <table className="w-full border-collapse">
                      <thead className="bg-[#F8FAFC] text-[#64748B]">
                        <tr>
                          <th className="px-3 py-2 text-left font-medium">行号</th>
                          <th className="px-3 py-2 text-left font-medium">凭证号</th>
                          <th className="px-3 py-2 text-left font-medium">剔除原因</th>
                        </tr>
                      </thead>
                      <tbody>
                        {dirtyRecords.map((d) => (
                          <tr key={d.row_number} className="border-t border-[#F1F5F9]">
                            <td className="px-3 py-2 tabular-nums text-[#64748B]">{d.row_number}</td>
                            <td className="px-3 py-2 font-mono text-[#0F172A]">{d.voucher_id}</td>
                            <td className="px-3 py-2 text-[#DC2626]">{d.reasons.join('；')}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {reversalPairs.length > 0 && (
                <div>
                  <div className="font-medium text-[#475569] mb-2">红字冲销已配对</div>
                  <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                    <table className="w-full border-collapse">
                      <thead className="bg-[#F8FAFC] text-[#64748B]">
                        <tr>
                          <th className="px-3 py-2 text-left font-medium">原凭证</th>
                          <th className="px-3 py-2 text-left font-medium">红字凭证</th>
                          <th className="px-3 py-2 text-left font-medium">往来单位</th>
                          <th className="px-3 py-2 text-right font-medium">对冲金额</th>
                        </tr>
                      </thead>
                      <tbody>
                        {reversalPairs.map((p) => (
                          <tr
                            key={`${p.original_voucher_id}-${p.reversal_voucher_id}`}
                            className="border-t border-[#F1F5F9]"
                          >
                            <td className="px-3 py-2 font-mono text-[#0F172A]">{p.original_voucher_id}</td>
                            <td className="px-3 py-2 font-mono text-[#0F172A]">{p.reversal_voucher_id}</td>
                            <td className="px-3 py-2 text-[#475569]">{p.vendor}</td>
                            <td className="px-3 py-2 text-right tabular-nums text-[#0F172A]">¥{p.amount}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {unmatchedReversals.length > 0 && (
                <div>
                  <div className="font-medium text-[#475569] mb-2">未配对红字冲销凭证</div>
                  <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                    <table className="w-full border-collapse">
                      <thead className="bg-[#F8FAFC] text-[#64748B]">
                        <tr>
                          <th className="px-3 py-2 text-left font-medium">行号</th>
                          <th className="px-3 py-2 text-left font-medium">凭证号</th>
                          <th className="px-3 py-2 text-left font-medium">日期</th>
                          <th className="px-3 py-2 text-left font-medium">往来单位</th>
                          <th className="px-3 py-2 text-left font-medium">摘要</th>
                          <th className="px-3 py-2 text-right font-medium">金额</th>
                        </tr>
                      </thead>
                      <tbody>
                        {unmatchedReversals.map((u) => (
                          <tr
                            key={`${u.voucher_id}-${u.row_number}`}
                            className="border-t border-[#F1F5F9]"
                          >
                            <td className="px-3 py-2 tabular-nums text-[#64748B]">{u.row_number}</td>
                            <td className="px-3 py-2 font-mono text-[#0F172A]">{u.voucher_id}</td>
                            <td className="px-3 py-2 tabular-nums text-[#64748B]">{u.expense_date}</td>
                            <td className="px-3 py-2 text-[#475569]">{u.vendor}</td>
                            <td className="px-3 py-2 text-[#D97706]">{u.note}</td>
                            <td className="px-3 py-2 text-right tabular-nums text-[#0F172A]">¥{u.amount}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* 浮动批量操作条 */}
      {checkedIds.size > 0 && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-40 bg-[#0F172A] text-white px-5 py-2.5 rounded-full shadow-xl flex items-center gap-4 text-xs">
          <span className="tabular-nums font-medium">已选 {checkedIds.size} 项</span>
          <span className="tabular-nums text-white/80">
            <AmountText cents={selectedCents} className="text-white" />
          </span>
          <button
            type="button"
            onClick={() => handleBatchUpdate('FALSE_POSITIVE')}
            disabled={batchSaving}
            className="px-3.5 py-1.5 rounded-full bg-[#334155] hover:bg-[#475569] text-white font-medium min-w-[96px] transition-colors"
          >
            {batchSaving ? '处理中…' : '批量排除疑点'}
          </button>
          <button
            type="button"
            onClick={() => handleBatchUpdate('CONFIRMED')}
            disabled={batchSaving}
            className="px-3.5 py-1.5 rounded-full bg-[#0057FF] hover:bg-[#0046CC] text-white font-medium min-w-[104px] transition-colors"
          >
            {batchSaving ? '处理中…' : '批量确认为发现'}
          </button>
          <button
            type="button"
            onClick={() => setCheckedIds(new Set())}
            className="text-white/70 hover:text-white pl-1"
          >
            取消
          </button>
        </div>
      )}
    </div>
  );
}
