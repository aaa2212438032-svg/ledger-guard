import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, ChevronDown, ChevronRight, Download, Upload } from 'lucide-react';
import { AmountText } from '../components/AmountText';
import { PaginationBar } from '../components/PaginationBar';
import { uploadBankReconciliation } from '../api';
import type { ReconciliationResponse } from '../types';
import { groupConsolidatedPayments, yuanToCents } from '../utils/audit';
import { downloadBankTemplateXlsx } from '../utils/templates';

export function ReconPage({
  batchId,
  reconciliation,
  onUpdated,
  onSelectVoucher,
  onToast,
}: {
  batchId: number;
  reconciliation: ReconciliationResponse | null;
  onUpdated: (res: ReconciliationResponse) => void;
  onSelectVoucher: (voucherId: string) => void;
  onToast: (msg: string) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [toleranceDays, setToleranceDays] = useState(3);
  const [feeTolerance, setFeeTolerance] = useState('5.00');
  const [consolidated, setConsolidated] = useState(true);
  const [fuzzyParty, setFuzzyParty] = useState(true);
  const [taxRateMatch, setTaxRateMatch] = useState(true);
  const [splitPaymentMatch, setSplitPaymentMatch] = useState(true);
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'DIFF' | 'MATCHED' | 'BOOK_ONLY' | 'BANK_ONLY' | 'AMOUNT_MISMATCH'>('DIFF');
  const [loading, setLoading] = useState(false);
  const [showGroups, setShowGroups] = useState(true);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);

  useEffect(() => {
    setPage(1);
    setExpandedId(null);
  }, [batchId, statusFilter, pageSize]);

  const handleUpload = async (file: File) => {
    const feeNum = Number(feeTolerance.trim());
    if (!Number.isFinite(feeNum) || feeNum < 0 || feeNum > 50) {
      onToast('手续费容限必须为 0 到 50 之间的有效数字');
      return;
    }
    setLoading(true);
    try {
      const res = await uploadBankReconciliation(batchId, file, {
        dateToleranceDays: toleranceDays,
        enableConsolidatedMatching: consolidated,
        feeToleranceYuan: feeNum.toFixed(2),
        enableFuzzyCounterparty: fuzzyParty,
        enableTaxRateMatching: taxRateMatch,
        enableSplitPaymentMatching: splitPaymentMatch,
      });
      onUpdated(res);
      onToast('银企对账完成');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '对账失败');
    } finally {
      setLoading(false);
    }
  };

  const groups = useMemo(
    () => (reconciliation ? groupConsolidatedPayments(reconciliation.items) : []),
    [reconciliation]
  );

  const filteredItems = useMemo(() => {
    if (!reconciliation) return [];
    return reconciliation.items.filter((it) => {
      if (statusFilter === 'ALL') return true;
      if (statusFilter === 'DIFF') return it.match_status !== 'MATCHED';
      return it.match_status === statusFilter;
    });
  }, [reconciliation, statusFilter]);

  const pagedItems = useMemo(() => {
    const start = (page - 1) * pageSize;
    return filteredItems.slice(start, start + pageSize);
  }, [filteredItems, page, pageSize]);

  const renderStatus = (code: string) => {
    if (code === 'MATCHED') return <span className="text-xs text-[#94A3B8] whitespace-nowrap">已勾稽</span>;
    if (code === 'AMOUNT_MISMATCH') {
      return (
        <span className="inline-block px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FEF2F2] text-[#DC2626] whitespace-nowrap">
          金额差异
        </span>
      );
    }
    if (code === 'BOOK_ONLY') {
      return (
        <span className="inline-block px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FEF2F2] text-[#DC2626] whitespace-nowrap">
          企付银未付
        </span>
      );
    }
    return (
      <span className="inline-block px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FFFBEB] text-[#D97706] whitespace-nowrap">
        银付企未付
      </span>
    );
  };

  return (
    <div className="space-y-4">
      <div className="lg-card p-4 flex flex-wrap items-center gap-4">
        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          disabled={loading}
          className="lg-btn-primary h-9 px-4 text-xs font-medium inline-flex items-center gap-1.5 min-w-[132px] justify-center"
        >
          <Upload className="w-3.5 h-3.5" />
          {loading ? '核对中…' : '上传银行流水'}
        </button>
        <button
          type="button"
          onClick={downloadBankTemplateXlsx}
          className="lg-btn-secondary h-9 px-3.5 text-xs font-medium inline-flex items-center gap-1.5"
        >
          <Download className="w-3.5 h-3.5" />
          下载银行流水模板 (.xlsx)
        </button>
        <input
          ref={inputRef}
          type="file"
          accept=".csv,.tsv,.xlsx,.xls"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) handleUpload(f);
            e.target.value = '';
          }}
        />
        <label className="inline-flex items-center gap-1.5 text-xs text-[#64748B]">
          宽限期
          <input
            type="number"
            min={0}
            max={15}
            value={toleranceDays}
            onChange={(e) => setToleranceDays(Number(e.target.value) || 0)}
            className="w-14 h-8 px-2 border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] tabular-nums outline-none focus:border-[#0057FF]"
          />
          日
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-[#64748B]">
          手续费容限
          <input
            type="text"
            value={feeTolerance}
            onChange={(e) => setFeeTolerance(e.target.value)}
            className="w-16 h-8 px-2 border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] tabular-nums outline-none focus:border-[#0057FF]"
          />
          元
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-[#0F172A] cursor-pointer">
          <input
            type="checkbox"
            checked={consolidated}
            onChange={(e) => setConsolidated(e.target.checked)}
            className="accent-[#0057FF]"
          />
          汇总付款勾稽
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-[#0F172A] cursor-pointer">
          <input
            type="checkbox"
            checked={fuzzyParty}
            onChange={(e) => setFuzzyParty(e.target.checked)}
            className="accent-[#0057FF]"
          />
          往来单位归并
        </label>
        <label
          title="自动识别不含税入账与含增值税银行实付（1%/3%/6%/9%/13% 税率）"
          className="inline-flex items-center gap-1.5 text-xs text-[#0F172A] cursor-pointer"
        >
          <input
            type="checkbox"
            checked={taxRateMatch}
            onChange={(e) => setTaxRateMatch(e.target.checked)}
            className="accent-[#0057FF]"
          />
          增值税价税合计匹配
        </label>
        <label
          title="自动识别单笔报销由银行拆分为 2 笔及以上付款的 1 对 N 分批结算"
          className="inline-flex items-center gap-1.5 text-xs text-[#0F172A] cursor-pointer"
        >
          <input
            type="checkbox"
            checked={splitPaymentMatch}
            onChange={(e) => setSplitPaymentMatch(e.target.checked)}
            className="accent-[#0057FF]"
          />
          分批付款核销 (1对N)
        </label>
      </div>

      {!reconciliation ? (
        <div
          onClick={() => inputRef.current?.click()}
          className="lg-card py-20 flex flex-col items-center justify-center gap-2.5 text-center cursor-pointer hover:bg-[#F8FAFC] transition-colors"
        >
          <div className="w-11 h-11 rounded-2xl bg-[#EFF6FF] text-[#0057FF] flex items-center justify-center">
            <Upload className="w-5 h-5" />
          </div>
          <div className="text-sm font-semibold text-[#0F172A]">尚未执行银企对账</div>
          <div className="text-xs text-[#64748B]">上传 CSV / TSV / Excel 银行对账单开始核对</div>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
            <div className="lg-card p-4 xl:p-5 min-w-0">
              <div className="text-xs text-[#64748B] mb-2">账面发生总额</div>
              <AmountText
                cents={yuanToCents(reconciliation.summary.book_total)}
                large
                className="!text-[20px] xl:!text-[24px] whitespace-nowrap"
              />
            </div>
            <div className="lg-card p-4 xl:p-5 min-w-0">
              <div className="text-xs text-[#64748B] mb-2">银行实付总额</div>
              <AmountText
                cents={yuanToCents(reconciliation.summary.bank_total)}
                large
                className="!text-[20px] xl:!text-[24px] whitespace-nowrap"
              />
            </div>
            <div className="lg-card p-4 xl:p-5 min-w-0">
              <div className="text-xs text-[#64748B] mb-2">银企勾稽率</div>
              <div className="text-[22px] xl:text-[26px] leading-none font-bold tabular-nums text-[#0057FF]">
                {reconciliation.summary.match_rate.toFixed(1)}
                <span className="text-sm font-normal text-[#94A3B8] ml-0.5">%</span>
              </div>
            </div>
            <div className="lg-card p-4 xl:p-5 min-w-0">
              <div className="text-xs text-[#64748B] mb-2">核对差异项数</div>
              <div
                className={`text-[22px] xl:text-[26px] leading-none font-bold tabular-nums ${
                  reconciliation.summary.mismatch_count +
                    reconciliation.summary.book_only_count +
                    reconciliation.summary.bank_only_count >
                  0
                    ? 'text-[#DC2626]'
                    : 'text-[#0F172A]'
                }`}
              >
                {reconciliation.summary.mismatch_count +
                  reconciliation.summary.book_only_count +
                  reconciliation.summary.bank_only_count}
                <span className="text-sm font-normal text-[#94A3B8] ml-1">项</span>
              </div>
            </div>
          </div>

          {groups.length > 0 && (
            <div className="lg-card overflow-hidden">
              <button
                type="button"
                onClick={() => setShowGroups((v) => !v)}
                className="w-full flex items-center justify-between px-5 py-3.5 text-sm font-semibold text-[#0F172A] hover:bg-[#F8FAFC]"
              >
                <span>汇总付款勾稽（N 对 1 · {groups.length} 组）</span>
                {showGroups ? (
                  <ChevronDown className="w-4 h-4 text-[#64748B]" />
                ) : (
                  <ChevronRight className="w-4 h-4 text-[#64748B]" />
                )}
              </button>
              {showGroups && (
                <div className="px-5 pb-4 pt-3 border-t border-[#E2E8F0] space-y-2.5">
                  {groups.map((g) => {
                    const bookSum = g.expenses.reduce((s, e) => s + yuanToCents(e.book_amount), 0);
                    const diffCents = bookSum - g.total_bank_cents;
                    return (
                      <div
                        key={g.bank_tx_id}
                        className="grid grid-cols-12 items-center gap-3 px-4 py-3 bg-[#F8FAFC] border border-[#E2E8F0] rounded-xl text-xs"
                      >
                        <div className="col-span-5 space-y-1">
                          {g.expenses.map((e) => (
                            <div
                              key={e.id}
                              onClick={() => e.voucher_id && onSelectVoucher(e.voucher_id)}
                              className="flex justify-between font-mono tabular-nums cursor-pointer hover:text-[#0057FF]"
                            >
                              <span>{e.voucher_id}</span>
                              <AmountText cents={yuanToCents(e.book_amount)} />
                            </div>
                          ))}
                        </div>
                        <div className="col-span-2 flex flex-col items-center justify-center text-[#0057FF]">
                          <ArrowRight className="w-4 h-4" />
                          {diffCents !== 0 && (
                            <span className="text-[11px] text-[#D97706] mt-0.5 tabular-nums">
                              尾差 {(Math.abs(diffCents) / 100).toFixed(2)}
                            </span>
                          )}
                        </div>
                        <div className="col-span-5 text-right">
                          <div className="font-mono font-semibold text-[#0F172A]">{g.bank_tx_id}</div>
                          <div className="text-[#64748B]">
                            {g.counterparty} · {g.tx_date}
                          </div>
                          <div className="font-semibold mt-0.5">
                            <AmountText cents={g.total_bank_cents} />
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          <div className="lg-card overflow-hidden">
            <div className="px-4 py-3 border-b border-[#E2E8F0] flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap gap-1.5">
                {(
                  [
                    ['DIFF', '仅看差异'],
                    ['ALL', '全部'],
                    ['AMOUNT_MISMATCH', '金额差异'],
                    ['BOOK_ONLY', '企付银未付'],
                    ['BANK_ONLY', '银付企未付'],
                    ['MATCHED', '已勾稽'],
                  ] as const
                ).map(([k, lbl]) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setStatusFilter(k)}
                    className={`px-3 py-1 text-xs rounded-full transition-colors ${
                      statusFilter === k
                        ? 'bg-[#0057FF] text-white font-medium'
                        : 'text-[#64748B] hover:bg-[#F1F5F9]'
                    }`}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-2.5">
                {(reconciliation.summary.tax_adjusted_count ?? 0) > 0 && (
                  <span className="text-xs text-[#0057FF] bg-[#EFF6FF] px-2.5 py-0.5 rounded-full tabular-nums">
                    含税匹配 {reconciliation.summary.tax_adjusted_count} 笔
                  </span>
                )}
                {(reconciliation.summary.split_payment_group_count ?? 0) > 0 && (
                  <span className="text-xs text-[#0057FF] bg-[#EFF6FF] px-2.5 py-0.5 rounded-full tabular-nums">
                    分批核销 {reconciliation.summary.split_payment_group_count} 组
                  </span>
                )}
                <span
                  className={`text-xs font-medium ${
                    reconciliation.summary.is_balanced ? 'text-[#059669]' : 'text-[#DC2626]'
                  }`}
                >
                  {reconciliation.summary.is_balanced ? '试算平衡' : '试算不平'}
                </span>
              </div>
            </div>
            <div className="max-h-[460px] overflow-auto">
              <table className="w-full text-xs border-collapse">
                <thead className="bg-[#F8FAFC] sticky top-0 text-[#64748B]">
                  <tr className="border-b border-[#E2E8F0]">
                    <th className="px-4 py-2.5 text-left font-medium whitespace-nowrap">状态</th>
                    <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">凭证号</th>
                    <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">银行流水号</th>
                    <th className="px-3 py-2.5 text-left font-medium min-w-[110px] whitespace-nowrap">往来单位</th>
                    <th className="px-3 py-2.5 text-right font-medium whitespace-nowrap">账面金额</th>
                    <th className="px-3 py-2.5 text-right font-medium whitespace-nowrap">银行金额</th>
                    <th className="px-4 py-2.5 text-left font-medium">核对说明</th>
                  </tr>
                </thead>
                <tbody>
                  {pagedItems.map((it) => {
                    const isExpanded = expandedId === it.id;
                    return (
                      <Fragment key={it.id}>
                        <tr
                          onClick={() => setExpandedId(isExpanded ? null : it.id)}
                          className={`h-[44px] border-b border-[#F1F5F9] last:border-0 cursor-pointer transition-colors ${
                            isExpanded ? 'bg-[#EFF6FF]' : 'hover:bg-[#F8FAFC]'
                          }`}
                        >
                          <td className="px-4">{renderStatus(it.match_status)}</td>
                          <td className="px-3 font-mono tabular-nums text-[#0F172A] whitespace-nowrap">
                            {it.voucher_id || '—'}
                          </td>
                          <td className="px-3 font-mono tabular-nums text-[#64748B] whitespace-nowrap">
                            {it.bank_tx_id || '—'}
                          </td>
                          <td className="px-3 text-[#0F172A]">{it.vendor || it.counterparty || '—'}</td>
                          <td className="px-3 text-right whitespace-nowrap">
                            <AmountText cents={yuanToCents(it.book_amount)} />
                          </td>
                          <td className="px-3 text-right whitespace-nowrap">
                            <AmountText cents={yuanToCents(it.bank_amount)} />
                          </td>
                          <td className="px-4 text-[#64748B]">{it.match_note}</td>
                        </tr>
                        {isExpanded && (
                          <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0]">
                            <td colSpan={7} className="px-5 py-3">
                              <div className="flex flex-wrap items-center justify-between gap-4">
                                <div className="flex flex-wrap gap-6 text-[#475569] tabular-nums">
                                  <span>账面日期：{it.expense_date || '—'}</span>
                                  <span>银行日期：{it.tx_date || '—'}</span>
                                  <span>差额：{it.diff_amount || '0.00'} 元</span>
                                  <span>说明：{it.match_note}</span>
                                </div>
                                {it.voucher_id && (
                                  <button
                                    type="button"
                                    onClick={(ev) => {
                                      ev.stopPropagation();
                                      if (it.voucher_id) onSelectVoucher(it.voucher_id);
                                    }}
                                    className="lg-btn-primary h-8 px-3.5 text-xs font-medium inline-flex items-center gap-1.5"
                                  >
                                    前往疑点复核
                                    <ArrowRight className="w-3.5 h-3.5" />
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <PaginationBar
              total={filteredItems.length}
              page={page}
              pageSize={pageSize}
              onPageChange={setPage}
              onPageSizeChange={setPageSize}
            />
          </div>
        </>
      )}
    </div>
  );
}
