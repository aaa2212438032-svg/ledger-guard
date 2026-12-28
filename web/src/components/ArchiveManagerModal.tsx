import { useCallback, useEffect, useState } from 'react';
import { Archive, History, RotateCcw, X } from 'lucide-react';
import {
  archiveBatch,
  listBatchAuditLogs,
  listBatches,
  restoreBatch,
} from '../api';
import type { BatchAuditLogItem, BatchListItem } from '../types';
import { formatShortTimestamp } from '../utils/audit';

const ACTION_LABELS: Record<string, { label: string; cls: string }> = {
  IMPORT: { label: '导入', cls: 'bg-[#EFF6FF] text-[#0057FF]' },
  ARCHIVE: { label: '归档', cls: 'bg-[#FFFBEB] text-[#D97706]' },
  RESTORE: { label: '恢复', cls: 'bg-[#ECFDF5] text-[#059669]' },
  DELETE: { label: '删除', cls: 'bg-[#FEF2F2] text-[#DC2626]' },
};

export function ArchiveManagerModal({
  open,
  currentBatch,
  onClose,
  onArchivedCurrent,
  onRestoredBatch,
  onToast,
}: {
  open: boolean;
  currentBatch: BatchListItem | null;
  onClose: () => void;
  onArchivedCurrent: (archivedId: number) => Promise<void>;
  onRestoredBatch: (restoredId: number) => Promise<void>;
  onToast: (msg: string) => void;
}) {
  const [tab, setTab] = useState<'archive' | 'logs'>('archive');
  const [archivedBatches, setArchivedBatches] = useState<BatchListItem[]>([]);
  const [logs, setLogs] = useState<BatchAuditLogItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [restoringId, setRestoringId] = useState<number | null>(null);
  const [operator, setOperator] = useState(
    () => localStorage.getItem('lg_last_reviewer') || ''
  );
  const [reason, setReason] = useState('');

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [allBatches, auditLogs] = await Promise.all([
        listBatches(200, true),
        listBatchAuditLogs(100),
      ]);
      setArchivedBatches(allBatches.filter((b) => b.is_archived));
      setLogs(auditLogs);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载归档记录失败');
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    if (open) {
      setReason('');
      loadData();
    }
  }, [open, loadData]);

  if (!open) return null;

  const handleArchiveCurrent = async () => {
    if (!currentBatch) return;
    setSubmitting(true);
    try {
      if (operator.trim()) {
        localStorage.setItem('lg_last_reviewer', operator.trim());
      }
      await archiveBatch(currentBatch.id, operator.trim(), reason.trim());
      setReason('');
      await onArchivedCurrent(currentBatch.id);
      await loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '归档批次失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleRestore = async (id: number) => {
    setRestoringId(id);
    try {
      await restoreBatch(id, operator.trim(), '人工恢复审计批次');
      await onRestoredBatch(id);
      await loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '恢复批次失败');
    } finally {
      setRestoringId(null);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-[#0F172A]/40 backdrop-blur-[2px] flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-[680px] max-h-[85vh] bg-white rounded-2xl shadow-2xl border border-[#E2E8F0] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-6 py-4 border-b border-[#E2E8F0] flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span className="w-8 h-8 rounded-xl bg-[#EFF6FF] text-[#0057FF] flex items-center justify-center">
              <Archive className="w-4 h-4" />
            </span>
            <h2 className="text-[15px] font-semibold text-[#0F172A]">
              批次归档与操作留痕
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭弹窗"
            className="w-8 h-8 rounded-lg text-[#64748B] hover:bg-[#F1F5F9] hover:text-[#0F172A] inline-flex items-center justify-center"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="px-6 pt-3 pb-2 border-b border-[#F1F5F9] flex items-center gap-2">
          <button
            type="button"
            onClick={() => setTab('archive')}
            className={`px-3.5 py-1.5 text-xs rounded-full transition-colors inline-flex items-center gap-1.5 ${
              tab === 'archive'
                ? 'bg-[#0057FF] text-white font-medium'
                : 'text-[#64748B] hover:bg-[#F1F5F9]'
            }`}
          >
            <Archive className="w-3.5 h-3.5" />
            归档管理（{archivedBatches.length}）
          </button>
          <button
            type="button"
            onClick={() => setTab('logs')}
            className={`px-3.5 py-1.5 text-xs rounded-full transition-colors inline-flex items-center gap-1.5 ${
              tab === 'logs'
                ? 'bg-[#0057FF] text-white font-medium'
                : 'text-[#64748B] hover:bg-[#F1F5F9]'
            }`}
          >
            <History className="w-3.5 h-3.5" />
            批次操作留痕（{logs.length}）
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-4 space-y-5">
          {tab === 'archive' ? (
            <>
              {currentBatch && (
                <div className="p-4 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0] space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-xs font-semibold text-[#0F172A]">
                      归档当前在用批次 #{currentBatch.id} · {currentBatch.source_file}
                    </div>
                    <span className="text-[11px] text-[#64748B]">
                      数据完整保留，随时可恢复
                    </span>
                  </div>
                  <div className="grid grid-cols-12 gap-2.5">
                    <input
                      type="text"
                      value={operator}
                      onChange={(e) => setOperator(e.target.value)}
                      placeholder="经办人姓名"
                      className="col-span-4 h-9 px-3 text-xs bg-white border border-[#E2E8F0] rounded-lg outline-none focus:border-[#0057FF]"
                    />
                    <input
                      type="text"
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      placeholder="归档原因（例如：项目已结项、重复导入）"
                      className="col-span-8 h-9 px-3 text-xs bg-white border border-[#E2E8F0] rounded-lg outline-none focus:border-[#0057FF]"
                    />
                  </div>
                  <div className="flex justify-end">
                    <button
                      type="button"
                      onClick={handleArchiveCurrent}
                      disabled={submitting}
                      className="h-8 px-4 rounded-lg text-xs font-medium bg-[#FFFBEB] text-[#B45309] border border-[#FDE68A] hover:bg-[#FEF3C7] min-w-[116px] transition-colors"
                    >
                      {submitting ? '归档中…' : '移入归档箱'}
                    </button>
                  </div>
                </div>
              )}

              <div>
                <div className="text-xs font-semibold text-[#475569] mb-2.5">
                  已归档批次
                </div>
                {loading ? (
                  <div className="py-8 text-center text-xs text-[#94A3B8]">
                    加载中…
                  </div>
                ) : archivedBatches.length === 0 ? (
                  <div className="py-8 text-center text-xs text-[#94A3B8] border border-dashed border-[#E2E8F0] rounded-xl">
                    暂无已归档的历史批次
                  </div>
                ) : (
                  <div className="divide-y divide-[#F1F5F9] border border-[#E2E8F0] rounded-xl overflow-hidden">
                    {archivedBatches.map((b) => (
                      <div
                        key={b.id}
                        className="px-4 py-3 flex items-center justify-between gap-3 hover:bg-[#F8FAFC]"
                      >
                        <div className="min-w-0">
                          <div className="text-xs font-medium text-[#0F172A] truncate">
                            #{b.id} · {b.source_file}
                          </div>
                          <div className="text-[11px] text-[#64748B] mt-0.5 tabular-nums">
                            归档于 {b.archived_at ? formatShortTimestamp(b.archived_at) : '—'}
                            {b.archive_reason ? ` · ${b.archive_reason}` : ''}
                            {' · '}有效样本 {b.clean_rows} 笔 / 疑点 {b.alert_count} 项
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleRestore(b.id)}
                          disabled={restoringId === b.id}
                          className="lg-btn-secondary h-8 px-3 text-xs font-medium inline-flex items-center gap-1.5 shrink-0 min-w-[78px] justify-center"
                        >
                          <RotateCcw className="w-3.5 h-3.5" />
                          {restoringId === b.id ? '恢复中…' : '恢复'}
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          ) : (
            <div>
              {loading ? (
                <div className="py-10 text-center text-xs text-[#94A3B8]">
                  加载留痕中…
                </div>
              ) : logs.length === 0 ? (
                <div className="py-10 text-center text-xs text-[#94A3B8]">
                  暂无操作留痕记录
                </div>
              ) : (
                <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                  <table className="w-full text-xs border-collapse">
                    <thead className="bg-[#F8FAFC] text-[#64748B]">
                      <tr className="border-b border-[#E2E8F0]">
                        <th className="px-3.5 py-2.5 text-left font-medium">操作</th>
                        <th className="px-3 py-2.5 text-left font-medium">批次</th>
                        <th className="px-3 py-2.5 text-left font-medium">经办人</th>
                        <th className="px-3 py-2.5 text-left font-medium">说明</th>
                        <th className="px-3.5 py-2.5 text-right font-medium">时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {logs.map((lg) => {
                        const meta = ACTION_LABELS[lg.action] || {
                          label: lg.action,
                          cls: 'bg-[#F1F5F9] text-[#475569]',
                        };
                        return (
                          <tr
                            key={lg.id}
                            className="border-b border-[#F1F5F9] last:border-0"
                          >
                            <td className="px-3.5 py-2.5 whitespace-nowrap">
                              <span
                                className={`inline-block px-2 py-0.5 rounded-full text-[11px] font-medium ${meta.cls}`}
                              >
                                {meta.label}
                              </span>
                            </td>
                            <td className="px-3 py-2.5 font-mono tabular-nums text-[#0F172A] whitespace-nowrap">
                              #{lg.batch_id}
                            </td>
                            <td className="px-3 py-2.5 text-[#475569] whitespace-nowrap">
                              {lg.operator || '系统'}
                            </td>
                            <td className="px-3 py-2.5 text-[#475569]">
                              {lg.reason || lg.source_file || '—'}
                            </td>
                            <td className="px-3.5 py-2.5 text-right text-[#94A3B8] tabular-nums whitespace-nowrap">
                              {formatShortTimestamp(lg.created_at)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
