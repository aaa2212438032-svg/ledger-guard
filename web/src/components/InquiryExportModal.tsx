import { useEffect, useState } from 'react';
import { Download, FileArchive, X } from 'lucide-react';
import {
  downloadInquiriesBlob,
  getInquiryDepartments,
  triggerBlobDownload,
} from '../api';
import type { InquiryDepartmentItem } from '../types';

export function InquiryExportModal({
  open,
  batchId,
  onClose,
  onToast,
}: {
  open: boolean;
  batchId: number | null;
  onClose: () => void;
  onToast: (msg: string) => void;
}) {
  const [departments, setDepartments] = useState<InquiryDepartmentItem[]>([]);
  const [selectedDept, setSelectedDept] = useState<string>('ALL');
  const [includeExcluded, setIncludeExcluded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    if (!open || !batchId) return;
    setLoading(true);
    getInquiryDepartments(batchId, includeExcluded)
      .then((list) => {
        setDepartments(list);
        setSelectedDept('ALL');
      })
      .catch((err) => onToast(err instanceof Error ? err.message : '读取部门列表失败'))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, batchId, includeExcluded]);

  if (!open || !batchId) return null;

  const handleExport = async () => {
    setExporting(true);
    try {
      const blob = await downloadInquiriesBlob(
        batchId,
        selectedDept === 'ALL' ? undefined : selectedDept,
        includeExcluded
      );
      const filename =
        selectedDept === 'ALL'
          ? `审计问询单_批次${batchId}_分部门打包.zip`
          : `审计问询单_批次${batchId}_${selectedDept}.xlsx`;
      triggerBlobDownload(blob, filename);
      onToast(selectedDept === 'ALL' ? '已导出全部门独立问询单 (.zip)' : `已导出 ${selectedDept} 问询单 (.xlsx)`);
      onClose();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '导出问询单失败');
    } finally {
      setExporting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#0F172A]/40 backdrop-blur-[2px] p-4"
      onClick={onClose}
    >
      <div
        className="bg-white rounded-2xl shadow-2xl w-full max-w-lg overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-[#E5EBF5]">
          <h2 className="text-[15px] font-semibold text-[#0F172A]">导出分部门《审计问询单》</h2>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 text-[#64748B] hover:text-[#0F172A] hover:bg-[#F4F7FC] rounded-lg"
            aria-label="关闭"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-6 space-y-4 text-xs">
          <div className="text-[#475569] leading-relaxed">
            各部门问询单严格按部门数据隔离，仅包含本部门待核实凭证并附带业务反馈填写栏。
          </div>

          <label className="inline-flex items-center gap-2 text-[#0F172A] cursor-pointer">
            <input
              type="checkbox"
              checked={includeExcluded}
              onChange={(e) => setIncludeExcluded(e.target.checked)}
              className="accent-[#0057FF] w-4 h-4"
            />
            包含「已排除」状态疑点
          </label>

          {loading ? (
            <div className="py-8 text-center text-[#94A3B8]">加载涉险部门清单…</div>
          ) : departments.length === 0 ? (
            <div className="py-8 text-center text-[#94A3B8]">当前条件下无可问询部门</div>
          ) : (
            <div className="space-y-2 max-h-[280px] overflow-y-auto">
              <label
                className={`flex items-center justify-between px-3.5 py-3 rounded-xl border cursor-pointer transition-colors ${
                  selectedDept === 'ALL'
                    ? 'border-[#0057FF] bg-[#EFF6FF]'
                    : 'border-[#E2E8F0] hover:bg-[#F8FAFC]'
                }`}
              >
                <span className="inline-flex items-center gap-2.5">
                  <input
                    type="radio"
                    name="inq_dept"
                    checked={selectedDept === 'ALL'}
                    onChange={() => setSelectedDept('ALL')}
                    className="accent-[#0057FF]"
                  />
                  <FileArchive className="w-4 h-4 text-[#0057FF]" />
                  <span className="font-semibold text-[#0F172A]">
                    全部门分别生成并打包（.zip，共 {departments.length} 个部门）
                  </span>
                </span>
              </label>

              {departments.map((d) => (
                <label
                  key={d.department}
                  className={`flex items-center justify-between px-3.5 py-2.5 rounded-xl border cursor-pointer transition-colors ${
                    selectedDept === d.department
                      ? 'border-[#0057FF] bg-[#EFF6FF]'
                      : 'border-[#E2E8F0] hover:bg-[#F8FAFC]'
                  }`}
                >
                  <span className="inline-flex items-center gap-2.5">
                    <input
                      type="radio"
                      name="inq_dept"
                      checked={selectedDept === d.department}
                      onChange={() => setSelectedDept(d.department)}
                      className="accent-[#0057FF]"
                    />
                    <span className="font-medium text-[#0F172A]">{d.department}</span>
                    <span className="text-[#64748B] tabular-nums">
                      {d.voucher_count} 笔
                    </span>
                  </span>
                  <span className="tabular-nums font-medium text-[#0F172A]">
                    ¥{Number(d.total_amount).toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
                  </span>
                </label>
              ))}
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2.5 px-6 py-4 bg-[#F8FAFC] border-t border-[#E5EBF5]">
          <button
            type="button"
            onClick={onClose}
            className="lg-btn-secondary h-9 px-4 text-xs font-medium"
          >
            取消
          </button>
          <button
            type="button"
            onClick={handleExport}
            disabled={exporting || departments.length === 0}
            className="lg-btn-primary h-9 px-5 text-xs font-semibold inline-flex items-center gap-1.5 min-w-[120px] justify-center"
          >
            <Download className="w-3.5 h-3.5" />
            {exporting ? '导出中…' : selectedDept === 'ALL' ? '导出打包 (.zip)' : '导出单表 (.xlsx)'}
          </button>
        </div>
      </div>
    </div>
  );
}
