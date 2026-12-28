import { Fragment, useEffect, useMemo, useState } from 'react';
import { ArrowRight, Download } from 'lucide-react';
import { AmountText } from '../components/AmountText';
import { PaginationBar } from '../components/PaginationBar';
import { triggerBlobDownload } from '../api';
import type { ExpenseRecordItem, VoucherQueueItem } from '../types';
import { yuanToCents } from '../utils/audit';

export function LedgerPage({
  batchId,
  expenses,
  queue,
  onSelectVoucher,
}: {
  batchId: number;
  expenses: ExpenseRecordItem[];
  queue: VoucherQueueItem[];
  onSelectVoucher: (voucherId: string) => void;
}) {
  const [deptFilter, setDeptFilter] = useState('ALL');
  const [catFilter, setCatFilter] = useState('ALL');
  const [stateFilter, setStateFilter] = useState<'ALL' | 'FLAGGED' | 'CLEAN'>('ALL');
  const [keyword, setKeyword] = useState('');
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);

  useEffect(() => {
    setPage(1);
    setExpandedKey(null);
  }, [batchId, deptFilter, catFilter, stateFilter, keyword, pageSize]);

  const { flaggedRowMap, flaggedVoucherMap } = useMemo(() => {
    const rowMap = new Map<string, VoucherQueueItem>();
    const voucherMap = new Map<string, VoucherQueueItem>();
    for (const q of queue) {
      let hasRowLevelMatch = false;
      for (const a of q.alerts || []) {
        const d = (a.details || {}) as Record<string, unknown>;
        const rawVids = Array.isArray(d.voucher_ids)
          ? d.voucher_ids.map(String)
          : d.voucher_id
          ? [String(d.voucher_id)]
          : [q.voucher_id];
        const rawRows = Array.isArray(d.row_numbers)
          ? d.row_numbers.map(Number).filter(Number.isFinite)
          : d.row_number !== undefined
          ? [Number(d.row_number)].filter(Number.isFinite)
          : [];

        if (rawRows.length > 0) {
          hasRowLevelMatch = true;
          if (rawVids.length === rawRows.length) {
            for (let i = 0; i < rawVids.length; i++) {
              if (rawVids[i] === q.voucher_id) {
                rowMap.set(`${q.voucher_id}#${rawRows[i]}`, q);
              }
            }
          } else {
            for (const rn of rawRows) {
              rowMap.set(`${q.voucher_id}#${rn}`, q);
            }
          }
        }
      }
      if (!hasRowLevelMatch) {
        voucherMap.set(q.voucher_id, q);
      }
    }
    return { flaggedRowMap: rowMap, flaggedVoucherMap: voucherMap };
  }, [queue]);

  const getFlaggedItem = (e: ExpenseRecordItem): VoucherQueueItem | undefined =>
    flaggedRowMap.get(`${e.voucher_id}#${e.row_number}`) ?? flaggedVoucherMap.get(e.voucher_id);

  const departments = useMemo(
    () => Array.from(new Set(expenses.map((e) => e.department).filter(Boolean))).sort(),
    [expenses]
  );

  const categories = useMemo(
    () => Array.from(new Set(expenses.map((e) => e.category).filter(Boolean))).sort(),
    [expenses]
  );

  const filtered = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    return expenses.filter((e) => {
      if (deptFilter !== 'ALL' && e.department !== deptFilter) return false;
      if (catFilter !== 'ALL' && e.category !== catFilter) return false;
      const isFlagged = Boolean(getFlaggedItem(e));
      if (stateFilter === 'FLAGGED' && !isFlagged) return false;
      if (stateFilter === 'CLEAN' && isFlagged) return false;
      if (q) {
        const hay = `${e.voucher_id} ${e.vendor} ${e.department} ${e.note}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [expenses, deptFilter, catFilter, stateFilter, keyword, flaggedRowMap, flaggedVoucherMap]);

  const filteredTotalCents = useMemo(
    () => filtered.reduce((s, e) => s + (e.amount_cents ?? yuanToCents(e.amount)), 0),
    [filtered]
  );

  const pagedRows = useMemo(() => {
    const start = (page - 1) * pageSize;
    return filtered.slice(start, start + pageSize);
  }, [filtered, page, pageSize]);

  const handleExportCsv = () => {
    const header = ['行号', '凭证号', '日期', '部门', '费用类别', '往来单位', '金额', '摘要', '状态'];
    const lines = filtered.map((e) => {
      const hit = getFlaggedItem(e);
      const status = hit ? hit.rule_labels.join('/') : '未见异常';
      return [
        e.row_number,
        e.voucher_id,
        e.expense_date,
        e.department,
        e.category,
        e.vendor,
        e.amount,
        e.note,
        status,
      ]
        .map((v) => `"${String(v ?? '').replace(/"/g, '""')}"`)
        .join(',');
    });
    const csv = '\uFEFF' + [header.join(','), ...lines].join('\n');
    triggerBlobDownload(new Blob([csv], { type: 'text/csv;charset=utf-8' }), `ledger_batch_${batchId}.csv`);
  };

  return (
    <div className="space-y-4">
      <div className="lg-card p-3.5 flex flex-wrap items-center gap-3">
        <select
          value={deptFilter}
          onChange={(e) => setDeptFilter(e.target.value)}
          className="h-9 px-2.5 text-sm border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
        >
          <option value="ALL">全部部门</option>
          {departments.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
        <select
          value={catFilter}
          onChange={(e) => setCatFilter(e.target.value)}
          className="h-9 px-2.5 text-sm border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
        >
          <option value="ALL">全部类别</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <select
          value={stateFilter}
          onChange={(e) => setStateFilter(e.target.value as typeof stateFilter)}
          className="h-9 px-2.5 text-sm border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
        >
          <option value="ALL">全部样本</option>
          <option value="FLAGGED">存在疑点</option>
          <option value="CLEAN">未见异常</option>
        </select>
        <input
          type="text"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          placeholder="搜索凭证号、往来单位、部门或摘要"
          className="flex-1 min-w-[200px] h-9 px-3 text-sm border border-[#E2E8F0] rounded-lg bg-[#F8FAFC] outline-none focus:bg-white focus:border-[#0057FF]"
        />
        <button
          type="button"
          onClick={handleExportCsv}
          className="lg-btn-secondary h-9 px-3.5 text-xs font-medium inline-flex items-center gap-1.5 min-w-[100px] justify-center"
        >
          <Download className="w-3.5 h-3.5" />
          导出明细
        </button>
      </div>

      <div className="lg-card overflow-hidden">
        <div className="px-4 py-2.5 bg-[#F8FAFC] border-b border-[#E2E8F0] flex items-center justify-between text-xs text-[#64748B]">
          <span className="tabular-nums">共 {filtered.length} 笔</span>
          <span className="inline-flex items-center gap-1.5">
            合计金额 <AmountText cents={filteredTotalCents} className="font-semibold text-[#0F172A]" />
          </span>
        </div>
        <div className="max-h-[600px] overflow-auto">
          <table className="w-full min-w-[820px] text-sm border-collapse">
            <thead className="bg-[#F8FAFC] sticky top-0 text-xs text-[#64748B]">
              <tr className="border-b border-[#E2E8F0]">
                <th className="px-4 py-2.5 text-left font-medium w-16 whitespace-nowrap">行号</th>
                <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">凭证号</th>
                <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">日期</th>
                <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">部门</th>
                <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">类别</th>
                <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap min-w-[120px]">往来单位</th>
                <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">摘要</th>
                <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">状态</th>
                <th className="px-4 py-2.5 text-right font-medium whitespace-nowrap">金额</th>
              </tr>
            </thead>
            <tbody>
              {pagedRows.length === 0 ? (
                <tr>
                  <td colSpan={9} className="py-12 text-center text-sm text-[#64748B]">
                    无匹配记录
                  </td>
                </tr>
              ) : (
                pagedRows.map((e) => {
                  const rowKey = `${e.voucher_id}-${e.row_number}`;
                  const hit = getFlaggedItem(e);
                  const isExpanded = expandedKey === rowKey;
                  return (
                    <Fragment key={rowKey}>
                      <tr
                        onClick={() => setExpandedKey(isExpanded ? null : rowKey)}
                        className={`h-[44px] border-b border-[#F1F5F9] last:border-0 transition-colors cursor-pointer ${
                          isExpanded ? 'bg-[#EFF6FF]' : 'hover:bg-[#F8FAFC]'
                        }`}
                      >
                        <td className="px-4 tabular-nums text-xs text-[#94A3B8]">{e.row_number}</td>
                        <td className="px-3 font-mono text-xs text-[#0F172A] tabular-nums whitespace-nowrap">
                          {e.voucher_id}
                        </td>
                        <td className="px-3 text-xs tabular-nums text-[#64748B] whitespace-nowrap">
                          {e.expense_date}
                        </td>
                        <td className="px-3 text-xs text-[#64748B] whitespace-nowrap">
                          {e.department}
                        </td>
                        <td className="px-3 text-xs text-[#64748B] whitespace-nowrap">
                          {e.category}
                        </td>
                        <td className="px-3 text-xs text-[#0F172A] whitespace-nowrap">{e.vendor}</td>
                        <td className="px-3 text-xs text-[#64748B] max-w-[200px] truncate">
                          {e.note}
                        </td>
                        <td className="px-3 text-xs whitespace-nowrap">
                          {hit ? (
                            <span
                              className={`inline-block px-2 py-0.5 text-[11px] font-medium rounded-full ${
                                hit.risk_level === 'HIGH'
                                  ? 'bg-[#FEF2F2] text-[#DC2626]'
                                  : 'bg-[#FFFBEB] text-[#D97706]'
                              }`}
                            >
                              {hit.rule_labels[0]}
                            </span>
                          ) : (
                            <span className="text-[#94A3B8]">未见异常</span>
                          )}
                        </td>
                        <td className="px-4 text-right text-xs whitespace-nowrap">
                          <AmountText cents={e.amount_cents ?? yuanToCents(e.amount)} />
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0]">
                          <td colSpan={9} className="px-5 py-3.5 text-xs">
                            <div className="flex flex-wrap items-center justify-between gap-4">
                              <div className="space-y-1 text-[#475569]">
                                <div>
                                  <span className="text-[#94A3B8]">完整摘要：</span>
                                  {e.note || '（无摘要）'}
                                </div>
                                <div className="tabular-nums">
                                  <span className="text-[#94A3B8]">凭证定位：</span>
                                  第 {e.row_number} 行 · {e.department} · {e.category} · {e.vendor}
                                </div>
                                {hit && (
                                  <div className="text-[#DC2626]">
                                    命中规则：{hit.rule_labels.join('、')}
                                  </div>
                                )}
                              </div>
                              {hit && (
                                <button
                                  type="button"
                                  onClick={(ev) => {
                                    ev.stopPropagation();
                                    onSelectVoucher(e.voucher_id);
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
                })
              )}
            </tbody>
          </table>
        </div>
        <PaginationBar
          total={filtered.length}
          page={page}
          pageSize={pageSize}
          onPageChange={setPage}
          onPageSizeChange={setPageSize}
        />
      </div>
    </div>
  );
}
