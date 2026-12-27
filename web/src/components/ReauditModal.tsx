import { useEffect, useState } from 'react';
import { RefreshCw, X } from 'lucide-react';
import { reauditBatch } from '../api';
import { DEFAULT_AUDIT_PARAMS } from '../types';
import type { AuditParams, ReauditBatchResponse } from '../types';

export function ReauditModal({
  open,
  batchId,
  initialParams,
  onClose,
  onCompleted,
}: {
  open: boolean;
  batchId: number | null;
  initialParams: AuditParams;
  onClose: () => void;
  onCompleted: (res: ReauditBatchResponse, nextParams: AuditParams) => void;
}) {
  const [params, setParams] = useState<AuditParams>({ ...DEFAULT_AUDIT_PARAMS });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (open) {
      setParams({ ...initialParams });
      setError('');
    }
  }, [open, initialParams]);

  if (!open || !batchId) return null;

  const handleSubmit = async () => {
    setLoading(true);
    setError('');
    try {
      const res = await reauditBatch(batchId, params);
      onCompleted(res, params);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '重新审计失败');
    } finally {
      setLoading(false);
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
          <h2 className="text-[15px] font-semibold text-[#0F172A]">
            调整参数并重跑审计 · 批次 #{batchId}
          </h2>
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
          {error && (
            <div className="px-3 py-2 text-[#DC2626] bg-[#FEF2F2] border border-[#FECACA] rounded-xl">
              {error}
            </div>
          )}

          <div className="grid grid-cols-2 gap-3.5">
            <div>
              <label className="block text-[#475569] mb-1">单笔审批权限线（元）</label>
              <input
                type="number"
                min={500}
                max={500000}
                step={500}
                value={params.splitThreshold}
                onChange={(e) =>
                  setParams((p) => ({
                    ...p,
                    splitThreshold: Math.max(500, Number(e.target.value) || 5000),
                  }))
                }
                className="w-full h-9 px-3 text-sm border border-[#E2E8F0] rounded-lg bg-white tabular-nums"
              />
            </div>
            <div>
              <label className="block text-[#475569] mb-1">实际执行的重要性（元）</label>
              <input
                type="number"
                min={0}
                step={100}
                value={params.materialityThreshold}
                onChange={(e) =>
                  setParams((p) => ({
                    ...p,
                    materialityThreshold: Math.max(0, Number(e.target.value) || 0),
                  }))
                }
                className="w-full h-9 px-3 text-sm border border-[#E2E8F0] rounded-lg bg-white tabular-nums"
              />
            </div>
            <div>
              <label className="block text-[#475569] mb-1">拆分审批核查期间（日）</label>
              <input
                type="number"
                min={1}
                max={30}
                value={params.splitWindowDays}
                onChange={(e) =>
                  setParams((p) => ({
                    ...p,
                    splitWindowDays: Math.min(30, Math.max(1, Number(e.target.value) || 1)),
                  }))
                }
                className="w-full h-9 px-3 text-sm border border-[#E2E8F0] rounded-lg bg-white tabular-nums"
              />
            </div>
            <div>
              <label className="block text-[#475569] mb-1">异常波动检测方法</label>
              <select
                value={params.outlierMethod}
                onChange={(e) =>
                  setParams((p) => ({
                    ...p,
                    outlierMethod: e.target.value === 'iqr' ? 'iqr' : 'log_iqr',
                  }))
                }
                className="w-full h-9 px-2.5 text-sm border border-[#E2E8F0] rounded-lg bg-white"
              >
                <option value="log_iqr">对数四分位距（右偏稳健）</option>
                <option value="iqr">标准四分位距</option>
              </select>
            </div>
          </div>

          <div className="space-y-2.5 pt-1 text-[#0F172A]">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={params.enableTimingRules}
                onChange={(e) => setParams((p) => ({ ...p, enableTimingRules: e.target.checked }))}
                className="accent-[#0057FF] w-4 h-4"
              />
              非工作日及截止期测试
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={params.exemptTravelWeekend}
                onChange={(e) =>
                  setParams((p) => ({ ...p, exemptTravelWeekend: e.target.checked }))
                }
                className="accent-[#0057FF] w-4 h-4"
              />
              非工作日测试豁免差旅及交通类
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={params.enableKeywordRules}
                onChange={(e) => setParams((p) => ({ ...p, enableKeywordRules: e.target.checked }))}
                className="accent-[#0057FF] w-4 h-4"
              />
              凭证摘要异常关键词检查
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={params.enableFuzzyVendor}
                onChange={(e) => setParams((p) => ({ ...p, enableFuzzyVendor: e.target.checked }))}
                className="accent-[#0057FF] w-4 h-4"
              />
              往来单位名称归并及稳健统计
            </label>
          </div>

          <div className="px-3 py-2 bg-[#FFFBEB] text-[#B45309] rounded-xl leading-relaxed">
            重跑将基于本批次已入库流水刷新审计疑点，并重置当前批次的人工复核状态及旧版已存报告。
          </div>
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
            onClick={handleSubmit}
            disabled={loading}
            className="lg-btn-primary h-9 px-5 text-xs font-semibold inline-flex items-center gap-1.5 min-w-[120px] justify-center"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {loading ? '重跑中…' : '立即重跑审计'}
          </button>
        </div>
      </div>
    </div>
  );
}
