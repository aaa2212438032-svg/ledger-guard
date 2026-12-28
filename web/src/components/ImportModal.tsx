import { useState, useRef } from 'react';
import { Upload, X, Check, AlertCircle, FileSpreadsheet, ChevronDown, ChevronRight } from 'lucide-react';
import { commitIngestFile, inspectIngestFile } from '../api';
import { DEFAULT_AUDIT_PARAMS } from '../types';
import type { AuditParams, IngestInspectResponse, UploadAuditResponse } from '../types';
import { downloadExpenseTemplateXlsx } from '../utils/templates';

const FIELD_LABELS: Array<{ key: string; label: string }> = [
  { key: 'voucher_id', label: '凭证号' },
  { key: 'expense_date', label: '日期' },
  { key: 'department', label: '部门' },
  { key: 'category', label: '费用类别' },
  { key: 'vendor', label: '往来单位' },
  { key: 'amount', label: '金额（单列）' },
  { key: 'debit_amount', label: '借方金额' },
  { key: 'credit_amount', label: '贷方金额' },
  { key: 'note', label: '摘要' },
];

export function ImportModal({
  open,
  onClose,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (result: UploadAuditResponse) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [step, setStep] = useState<1 | 2>(1);
  const [file, setFile] = useState<File | null>(null);
  const [inspectData, setInspectData] = useState<IngestInspectResponse | null>(null);
  const [sheetName, setSheetName] = useState('');
  const [headerRow1, setHeaderRow1] = useState(1);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [saveTpl, setSaveTpl] = useState(false);
  const [tplName, setTplName] = useState('');
  const [auditParams, setAuditParams] = useState<AuditParams>({ ...DEFAULT_AUDIT_PARAMS });
  const [showMoreParams, setShowMoreParams] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  if (!open) return null;

  const resetAndClose = () => {
    setStep(1);
    setFile(null);
    setInspectData(null);
    setError('');
    setSaveTpl(false);
    setTplName('');
    setShowMoreParams(false);
    onClose();
  };

  const applyInspect = (data: IngestInspectResponse) => {
    setInspectData(data);
    setSheetName(data.selected_sheet);
    setHeaderRow1(data.header_row_index + 1);
    const nextMap: Record<string, string> = {};
    for (const [k, v] of Object.entries(data.mapping_suggestions)) {
      if (v.source_col) nextMap[k] = v.source_col;
    }
    setMapping(nextMap);
  };

  const handleFilePick = (picked: File) => {
    setFile(picked);
    setError('');
  };

  const handleInspect = async () => {
    if (!file) {
      setError('请先选择需要导入的账表文件');
      return;
    }
    setError('');
    setLoading(true);
    try {
      const res = await inspectIngestFile(file, 'expense');
      applyInspect(res);
      setStep(2);
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取文件失败');
    } finally {
      setLoading(false);
    }
  };

  const handleReInspect = async (nextSheet: string, nextHeader1: number) => {
    if (!file) return;
    setLoading(true);
    setError('');
    try {
      const res = await inspectIngestFile(file, 'expense', nextSheet, nextHeader1 - 1);
      applyInspect(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : '重新解析失败');
    } finally {
      setLoading(false);
    }
  };

  const handleCommit = async () => {
    if (!file) return;
    setLoading(true);
    setError('');
    try {
      const result = await commitIngestFile({
        file,
        sheetName,
        headerRowIndex: headerRow1 - 1,
        columnMapping: mapping,
        saveTemplateName: saveTpl ? tplName.trim() : '',
        auditParams,
      });
      onImported(result);
      resetAndClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '导入执行失败');
    } finally {
      setLoading(false);
    }
  };

  const colOptions = ['', ...(inspectData?.headers.filter(Boolean) || [])];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#0F172A]/40 backdrop-blur-[2px] p-4"
      onClick={resetAndClose}
    >
      <div
        className="bg-white rounded-2xl shadow-2xl w-full max-w-4xl max-h-[90vh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-[#E5EBF5]">
          <div className="flex items-center gap-5">
            <h2 className="text-[16px] font-semibold text-[#0F172A]">导入账表</h2>
            <div className="flex items-center gap-2 text-xs">
              <span
                className={`px-2.5 py-1 rounded-full ${
                  step === 1 ? 'bg-[#0057FF] text-white font-medium' : 'text-[#64748B]'
                }`}
              >
                1. 选择文件与参数
              </span>
              <span className="text-[#CBD5E1]">→</span>
              <span
                className={`px-2.5 py-1 rounded-full ${
                  step === 2 ? 'bg-[#0057FF] text-white font-medium' : 'text-[#64748B]'
                }`}
              >
                2. 预览映射与合计核对
              </span>
            </div>
          </div>
          <button
            onClick={resetAndClose}
            className="p-1.5 text-[#64748B] hover:text-[#0F172A] hover:bg-[#F4F7FC] rounded-lg"
            aria-label="关闭"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-6 overflow-y-auto flex-1 space-y-5">
          {error && (
            <div className="flex items-center gap-2 px-3.5 py-2.5 text-sm text-[#DC2626] bg-[#FEF2F2] border border-[#FECACA] rounded-xl">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {step === 1 ? (
            <div className="space-y-5">
              <div
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  const f = e.dataTransfer.files?.[0];
                  if (f) handleFilePick(f);
                }}
                onClick={() => inputRef.current?.click()}
                className="border-2 border-dashed border-[#CBD5E1] hover:border-[#0057FF] rounded-2xl py-10 px-8 flex flex-col items-center justify-center gap-2.5 cursor-pointer bg-[#F8FAFF] transition-colors"
              >
                <div className="w-12 h-12 rounded-2xl bg-[#EBF2FF] text-[#0057FF] flex items-center justify-center">
                  <Upload className="w-5 h-5" />
                </div>
                <div className="text-sm font-medium text-[#0F172A]">
                  {file ? `已选择：${file.name}` : '拖入或点击选择费用明细文件'}
                </div>
                <div className="text-xs text-[#64748B]">
                  支持 XLSX · XLSM · XLS · CSV · TSV · TXT
                </div>
                <input
                  ref={inputRef}
                  type="file"
                  accept=".csv,.xlsx,.xlsm,.xls,.tsv,.txt"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) handleFilePick(f);
                  }}
                />
              </div>

              <div className="flex items-center justify-start">
                <button
                  type="button"
                  onClick={downloadExpenseTemplateXlsx}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-[#0057FF] hover:underline"
                >
                  <FileSpreadsheet className="w-3.5 h-3.5" />
                  下载标准费用表模板 (.xlsx)
                </button>
              </div>

              {/* 3 项核心审计实务参数 */}
              <div className="rounded-2xl bg-[#F4F7FC] p-4 space-y-3.5">
                <div className="text-xs font-semibold text-[#0F172A]">审计实务参数</div>
                <div className="grid grid-cols-12 gap-4 items-center">
                  <div className="col-span-5">
                    <label className="block text-xs text-[#475569] mb-1">
                      单笔审批权限线（元）
                    </label>
                    <input
                      type="number"
                      min={500}
                      max={500000}
                      step={500}
                      value={auditParams.splitThreshold}
                      onChange={(e) =>
                        setAuditParams((p) => ({
                          ...p,
                          splitThreshold: Math.max(500, Number(e.target.value) || 5000),
                        }))
                      }
                      className="w-full h-9 px-3 text-sm border border-[#DBE3F0] rounded-lg bg-white tabular-nums"
                    />
                  </div>
                  <div className="col-span-7 space-y-2 pt-4">
                    <label className="flex items-center gap-2 text-xs text-[#0F172A] cursor-pointer">
                      <input
                        type="checkbox"
                        checked={auditParams.allowReversals}
                        onChange={(e) =>
                          setAuditParams((p) => ({ ...p, allowReversals: e.target.checked }))
                        }
                        className="accent-[#0057FF] w-4 h-4"
                      />
                      识别红字冲销凭证并自动对冲
                    </label>
                    <label className="flex items-center gap-2 text-xs text-[#0F172A] cursor-pointer">
                      <input
                        type="checkbox"
                        checked={auditParams.exemptTravelWeekend}
                        onChange={(e) =>
                          setAuditParams((p) => ({
                            ...p,
                            exemptTravelWeekend: e.target.checked,
                          }))
                        }
                        className="accent-[#0057FF] w-4 h-4"
                      />
                      非工作日测试豁免差旅及交通类
                    </label>
                  </div>
                </div>

                <div>
                  <button
                    type="button"
                    onClick={() => setShowMoreParams((v) => !v)}
                    className="inline-flex items-center gap-1 text-xs font-medium text-[#475569] hover:text-[#0057FF]"
                  >
                    {showMoreParams ? (
                      <ChevronDown className="w-3.5 h-3.5" />
                    ) : (
                      <ChevronRight className="w-3.5 h-3.5" />
                    )}
                    更多审计参数
                  </button>
                  {showMoreParams && (
                    <div className="grid grid-cols-2 gap-3 mt-3 pt-3 border-t border-[#E5EBF5] text-xs">
                      <label className="block">
                        <span className="text-[#475569]">拆分审批核查期间（日）</span>
                        <input
                          type="number"
                          min={1}
                          max={30}
                          value={auditParams.splitWindowDays}
                          onChange={(e) => {
                            const raw = e.target.value;
                            setAuditParams((p) => ({
                              ...p,
                              splitWindowDays: raw === '' ? 1 : Math.max(1, Math.min(30, Number(raw))),
                            }));
                          }}
                          className="mt-1 w-full h-8 px-2.5 border border-[#DBE3F0] rounded-lg bg-white tabular-nums"
                        />
                      </label>
                      <label className="block">
                        <span className="text-[#475569]">实际执行的重要性（元）</span>
                        <input
                          type="number"
                          min={0}
                          step={100}
                          value={auditParams.materialityThreshold}
                          onChange={(e) =>
                            setAuditParams((p) => ({
                              ...p,
                              materialityThreshold: Math.max(0, Number(e.target.value) || 0),
                            }))
                          }
                          className="mt-1 w-full h-8 px-2.5 border border-[#DBE3F0] rounded-lg bg-white tabular-nums"
                        />
                      </label>
                      <label className="flex items-center gap-2 text-[#0F172A] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={auditParams.enableFuzzyVendor}
                          onChange={(e) =>
                            setAuditParams((p) => ({ ...p, enableFuzzyVendor: e.target.checked }))
                          }
                          className="accent-[#0057FF]"
                        />
                        启用往来单位名称归并及稳健统计
                      </label>
                      <label className="flex items-center gap-2 text-[#0F172A] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={auditParams.enableKeywordRules}
                          onChange={(e) =>
                            setAuditParams((p) => ({ ...p, enableKeywordRules: e.target.checked }))
                          }
                          className="accent-[#0057FF]"
                        />
                        凭证摘要异常关键词检查
                      </label>
                    </div>
                  )}
                </div>
              </div>
            </div>
          ) : inspectData ? (
            <div className="space-y-5">
              <div className="grid grid-cols-12 gap-3 items-end">
                <div className="col-span-5">
                  <label className="block text-xs font-medium text-[#475569] mb-1">
                    工作表
                  </label>
                  <select
                    value={sheetName}
                    onChange={(e) => {
                      const next = e.target.value;
                      setSheetName(next);
                      handleReInspect(next, headerRow1);
                    }}
                    className="w-full h-9 px-2.5 text-sm border border-[#DBE3F0] rounded-lg bg-white"
                  >
                    {inspectData.sheets.map((s) => (
                      <option key={s.name} value={s.name}>
                        {s.name}（{s.row_count} 行）
                      </option>
                    ))}
                  </select>
                </div>
                <div className="col-span-3">
                  <label className="block text-xs font-medium text-[#475569] mb-1">
                    表头行号
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={headerRow1}
                    onChange={(e) => setHeaderRow1(Math.max(1, Number(e.target.value) || 1))}
                    className="w-full h-9 px-2.5 text-sm border border-[#DBE3F0] rounded-lg bg-white tabular-nums"
                  />
                </div>
                <div className="col-span-4 flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => handleReInspect(sheetName, headerRow1)}
                    disabled={loading}
                    className="lg-btn-secondary h-9 px-3 text-xs font-medium min-w-[84px]"
                  >
                    {loading ? '解析中…' : '重新读取'}
                  </button>
                  {inspectData.matched_template && (
                    <span className="inline-flex items-center gap-1 text-xs text-[#0057FF] font-medium">
                      <Check className="w-3.5 h-3.5" />
                      命中模板：{inspectData.matched_template.template_name}
                    </span>
                  )}
                </div>
              </div>

              {inspectData.table_reconciliation.summary_row_count > 0 && (
                <div className="flex flex-wrap items-center gap-6 px-4 py-3 bg-[#EBF2FF] border border-[#C7DAFF] rounded-xl text-xs tabular-nums">
                  <span className="text-[#1E40AF] font-medium">
                    表内合计试算核对（已剥离 {inspectData.table_reconciliation.summary_row_count} 行汇总/页脚行）
                  </span>
                  <span>
                    原表合计 <strong>¥{inspectData.table_reconciliation.source_total || '—'}</strong>
                  </span>
                  <span>
                    解析明细汇总 <strong>¥{inspectData.table_reconciliation.parsed_total}</strong>
                  </span>
                  <span
                    className={
                      inspectData.table_reconciliation.diff_amount === '0.00' ||
                      !inspectData.table_reconciliation.diff_amount
                        ? 'text-[#059669] font-semibold'
                        : 'text-[#DC2626] font-semibold'
                    }
                  >
                    差额 ¥{inspectData.table_reconciliation.diff_amount || '—'}
                  </span>
                </div>
              )}

              <div className="border border-[#E5EBF5] rounded-xl overflow-x-auto max-h-48">
                <table className="w-full text-xs border-collapse">
                  <thead className="bg-[#F4F7FC] sticky top-0">
                    <tr>
                      {inspectData.headers.map((h, i) => (
                        <th
                          key={i}
                          className="text-left font-medium text-[#475569] px-2.5 py-2 border-b border-[#E5EBF5] whitespace-nowrap"
                        >
                          {h || `列${i + 1}`}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {inspectData.preview_rows.slice(0, 10).map((row, ri) => (
                      <tr key={ri} className="border-b border-[#F1F5F9] last:border-0">
                        {inspectData.headers.map((_, ci) => (
                          <td
                            key={ci}
                            className="px-2.5 py-1.5 text-[#0F172A] whitespace-nowrap max-w-[180px] truncate"
                          >
                            {row[ci] ?? ''}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div>
                <div className="text-xs font-semibold text-[#0F172A] mb-2">字段映射</div>
                <div className="grid grid-cols-3 gap-3">
                  {FIELD_LABELS.map(({ key, label }) => {
                    const conf = inspectData.mapping_suggestions[key]?.confidence || 'NONE';
                    const confLabel =
                      conf === 'HIGH'
                        ? '已自动匹配'
                        : conf === 'MEDIUM'
                          ? '建议确认'
                          : '未提供-将跳过对应程序';
                    return (
                      <div key={key}>
                        <label className="block text-[11px] text-[#475569] mb-1">
                          <span className="text-[#0F172A] font-medium">{label}</span>
                          <span
                            className={`ml-1 ${
                              conf === 'HIGH'
                                ? 'text-[#059669]'
                                : conf === 'MEDIUM'
                                  ? 'text-[#D97706]'
                                  : 'text-[#94A3B8]'
                            }`}
                          >
                            {confLabel}
                          </span>
                        </label>
                        <select
                          value={mapping[key] || ''}
                          onChange={(e) =>
                            setMapping((prev) => ({
                              ...prev,
                              [key]: e.target.value,
                            }))
                          }
                          className="w-full h-8 px-2 text-xs border border-[#DBE3F0] rounded-lg bg-white"
                        >
                          {colOptions.map((c) => (
                            <option key={c || '__none__'} value={c}>
                              {c || '不映射'}
                            </option>
                          ))}
                        </select>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="flex items-center gap-3 pt-1">
                <label className="inline-flex items-center gap-2 text-xs text-[#0F172A] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={saveTpl}
                    onChange={(e) => setSaveTpl(e.target.checked)}
                    className="accent-[#0057FF]"
                  />
                  保存为常用表头模板
                </label>
                {saveTpl && (
                  <input
                    type="text"
                    placeholder="如：金蝶费用明细"
                    value={tplName}
                    onChange={(e) => setTplName(e.target.value)}
                    className="h-8 px-2.5 text-xs border border-[#DBE3F0] rounded-lg bg-white w-56"
                  />
                )}
              </div>
            </div>
          ) : null}
        </div>

        <div className="flex items-center justify-between px-6 py-3.5 border-t border-[#E5EBF5] bg-[#F8FAFF]">
          <button
            type="button"
            onClick={() => (step === 2 ? setStep(1) : resetAndClose())}
            className="lg-btn-secondary h-9 px-4 text-xs font-medium min-w-[84px]"
          >
            {step === 2 ? '上一步' : '取消'}
          </button>
          {step === 1 ? (
            <button
              type="button"
              onClick={handleInspect}
              disabled={loading || !file}
              className="lg-btn-primary h-9 px-5 text-xs font-medium min-w-[116px]"
            >
              {loading ? '解析中…' : '解析预览'}
            </button>
          ) : (
            <button
              type="button"
              onClick={handleCommit}
              disabled={loading || (!mapping.amount && !mapping.debit_amount && !mapping.credit_amount)}
              className="lg-btn-primary h-9 px-5 text-xs font-medium min-w-[148px]"
            >
              {loading ? '导入中…' : '确认导入并执行审计'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
