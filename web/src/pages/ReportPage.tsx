import { useEffect, useMemo, useState } from 'react';
import { FileDown, FileText, ShieldCheck } from 'lucide-react';
import { exportReportDocxBlob, triggerBlobDownload } from '../api';
import { AmountText } from '../components/AmountText';
import { PaginationBar } from '../components/PaginationBar';
import type {
  AlertItem,
  BatchReportResponse,
  ReportCapabilitiesResponse,
  ReportMode,
} from '../types';
import { formatShortTimestamp, getRuleMeta, summarizeLiveReviewStatus, yuanToCents } from '../utils/audit';

const MODE_LABELS: Record<string, string> = {
  offline: '纯离线标准模板',
  cloud_masked: '已脱敏云端辅助',
  local_llm: '本地私有模型',
};

export function ReportPage({
  batchId,
  report,
  alertsAll,
  generating,
  reportMode,
  capabilities,
  onReportModeChange,
  onGenerate,
  onSelectVoucher,
  onToast,
}: {
  batchId: number;
  report: BatchReportResponse | null;
  alertsAll: AlertItem[];
  generating: boolean;
  reportMode: ReportMode;
  capabilities: ReportCapabilitiesResponse | null;
  onReportModeChange: (mode: ReportMode) => void;
  onGenerate: () => void;
  onSelectVoucher: (voucherId: string) => void;
  onToast: (msg: string) => void;
}) {
  const [exportingDocx, setExportingDocx] = useState(false);
  const [evPage, setEvPage] = useState(1);
  const [evPageSize, setEvPageSize] = useState(30);

  useEffect(() => {
    setEvPage(1);
  }, [batchId, report?.generated_at, evPageSize]);

  const evidenceRefs = report?.evidence_refs || [];
  const pagedEvidenceRefs = useMemo(() => {
    const start = (evPage - 1) * evPageSize;
    return evidenceRefs.slice(start, start + evPageSize);
  }, [evidenceRefs, evPage, evPageSize]);

  const modeOptions = capabilities?.modes || [
    { key: 'offline' as const, label: '纯离线标准模板', available: true, description: '零外网请求' },
    { key: 'cloud_masked' as const, label: '已脱敏云端辅助', available: false, description: '外发前脱敏' },
    { key: 'local_llm' as const, label: '本地私有模型', available: false, description: '内网模型接口' },
  ];

  const renderModeControl = () => (
    <div className="inline-flex items-center gap-1.5">
      <select
        value={reportMode === 'auto' ? (capabilities?.default_mode || 'offline') : reportMode}
        onChange={(e) => onReportModeChange(e.target.value as ReportMode)}
        aria-label="报告生成模式"
        className="h-8 px-2.5 text-xs border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] outline-none focus:border-[#0057FF]"
      >
        {modeOptions.map((opt) => (
          <option key={opt.key} value={opt.key} disabled={!opt.available}>
            {opt.label}{!opt.available ? '（未配置）' : ''}
          </option>
        ))}
      </select>
      <span
        title="外发前自动替换实体名称并剔除原始自由文本摘要"
        className="inline-flex items-center text-[#0057FF] cursor-help"
      >
        <ShieldCheck className="w-4 h-4" />
      </span>
    </div>
  );

  const handleExportDocx = async () => {
    if (!report) return;
    setExportingDocx(true);
    try {
      const liveSummary: Record<string, string> = {};
      for (const fd of report.structured_report?.findings || []) {
        liveSummary[fd.finding_id] = summarizeLiveReviewStatus(fd.alert_ids || [], alertsAll);
      }
      const blob = await exportReportDocxBlob({
        ...report,
        live_review_summary: liveSummary,
      });
      triggerBlobDownload(blob, `ledgerguard_report_batch_${batchId}.docx`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '导出 Word 失败');
    } finally {
      setExportingDocx(false);
    }
  };

  const handleExportMd = () => {
    if (!report) return;
    triggerBlobDownload(
      new Blob([report.report_markdown], { type: 'text/markdown;charset=utf-8' }),
      `ledgerguard_report_batch_${batchId}.md`
    );
  };

  if (!report) {
    return (
      <div className="lg-card py-24 flex flex-col items-center justify-center gap-4 text-center">
        <div className="w-12 h-12 rounded-2xl bg-[#EFF6FF] text-[#0057FF] flex items-center justify-center">
          <FileText className="w-6 h-6" />
        </div>
        <div className="text-sm font-semibold text-[#0F172A]">尚未出具专项内部审计报告</div>
        <div className="flex items-center gap-2.5">
          {renderModeControl()}
          <button
            type="button"
            onClick={onGenerate}
            disabled={generating}
            className="lg-btn-primary h-9 px-5 text-sm font-medium min-w-[116px]"
          >
            {generating ? '生成中…' : '出具报告'}
          </button>
        </div>
        <div className="text-[11px] text-[#94A3B8]">
          外发前自动替换实体名称并剔除原始自由文本摘要；纯离线模式零外网请求
        </div>
      </div>
    );
  }

  const structured = report.structured_report;
  const es = structured?.executive_summary;

  return (
    <div className="grid grid-cols-12 gap-5 items-start">
      {/* 左栏：白底轻盈报告纸张 */}
      <div className="lg-card col-span-8 p-9 space-y-6">
        <div className="space-y-3 border-b border-[#E2E8F0] pb-4">
          <div>
            <h2 className="text-xl font-bold text-[#0F172A] tracking-tight">
              关于费用报销流水的专项内部审计报告
            </h2>
            <div className="text-xs text-[#64748B] mt-1 font-mono tabular-nums">
              {es?.report_no || `LG-IA-${batchId}`} · {report.source_file} · {formatShortTimestamp(report.generated_at)}
            </div>
            <div className="text-[11px] text-[#64748B] mt-1">
              生成模式：{MODE_LABELS[report.report_mode_used || 'offline'] || '标准报告模式'}
              {(report.sanitized_entities_count ?? 0) > 0
                ? ` · 已脱敏 ${report.sanitized_entities_count} 个实体并剔除原始摘要`
                : ''}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {renderModeControl()}
            <button
              type="button"
              onClick={onGenerate}
              disabled={generating}
              className="lg-btn-secondary h-8 px-3 text-xs font-medium min-w-[84px]"
            >
              {generating ? '生成中…' : '重新出具'}
            </button>
            <button
              type="button"
              onClick={handleExportDocx}
              disabled={exportingDocx}
              className="lg-btn-primary h-8 px-3 text-xs font-medium inline-flex items-center gap-1 min-w-[104px] justify-center"
            >
              <FileDown className="w-3.5 h-3.5" />
              {exportingDocx ? '导出中…' : '导出 Word'}
            </button>
            <button
              type="button"
              onClick={handleExportMd}
              className="lg-btn-secondary h-8 px-3 text-xs font-medium min-w-[104px]"
            >
              导出 Markdown
            </button>
          </div>
        </div>

        {structured && es ? (
          <div className="space-y-7 text-sm leading-relaxed text-[#0F172A]">
            <div className="grid grid-cols-2 xl:grid-cols-4 gap-4 px-5 py-4 bg-[#F8FAFC] border border-[#E2E8F0] rounded-2xl">
              <div className="min-w-0">
                <div className="text-xs text-[#64748B] mb-1">综合评级</div>
                <div className="font-bold text-[#0057FF] text-[13px] leading-snug whitespace-nowrap">
                  {es.overall_rating}
                </div>
                <div className="text-xs text-[#94A3B8] tabular-nums">{es.total_score} 分</div>
              </div>
              <div className="min-w-0">
                <div className="text-xs text-[#64748B] mb-1">缺陷分布</div>
                <div className="text-xs tabular-nums space-y-0.5 text-[#334155]">
                  <div>高风险 {es.rating_counts.high} · 中风险 {es.rating_counts.medium}</div>
                  <div>低风险 {es.rating_counts.low}</div>
                </div>
              </div>
              <div className="min-w-0">
                <div className="text-xs text-[#64748B] mb-1">审计总体金额</div>
                <AmountText cents={yuanToCents(es.legal_total_amount)} className="font-semibold whitespace-nowrap" />
              </div>
              <div className="min-w-0">
                <div className="text-xs text-[#64748B] mb-1">例外事项金额</div>
                <AmountText cents={yuanToCents(es.dedup_risk_amount)} tone="danger" className="font-semibold whitespace-nowrap" />
              </div>
            </div>

            <section>
              <h3 className="text-[15px] font-bold mb-2 text-[#0F172A]">一、管理层摘要</h3>
              <p className="text-[#334155] text-[13.5px] leading-7">{structured.management_summary}</p>
            </section>

            <section className="space-y-4">
              <h3 className="text-[15px] font-bold text-[#0F172A]">二、主要审计发现</h3>
              {structured.findings.length === 0 ? (
                <div className="text-sm text-[#64748B]">本批次未检出规则异常。</div>
              ) : (
                structured.findings.map((fd) => (
                  <div key={fd.finding_id} className="border border-[#E2E8F0] rounded-2xl p-5 space-y-2.5 bg-white">
                    <div className="flex items-baseline justify-between gap-3">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-mono text-xs font-semibold text-[#0057FF]">
                          {fd.finding_id}
                        </span>
                        <span className="font-semibold text-[#0F172A]">{fd.title}</span>
                        {fd.rating === 'High' || fd.rating === 'Critical' ? (
                          <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FEF2F2] text-[#DC2626]">
                            高风险
                          </span>
                        ) : fd.rating === 'Low' ? (
                          <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#F1F5F9] text-[#475569]">
                            低风险
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[#FFFBEB] text-[#D97706]">
                            中风险
                          </span>
                        )}
                      </div>
                      <AmountText cents={yuanToCents(fd.total_finding_amount)} className="font-semibold" />
                    </div>
                    <div className="grid gap-1.5 text-xs text-[#475569] leading-6">
                      <div><strong className="text-[#0F172A]">标准：</strong>{fd.criteria}</div>
                      <div><strong className="text-[#0F172A]">成因：</strong>{fd.cause}</div>
                      <div><strong className="text-[#0F172A]">影响：</strong>{fd.effect}</div>
                      <div><strong className="text-[#0F172A]">建议：</strong>{fd.recommendation}</div>
                    </div>
                  </div>
                ))
              )}
            </section>

            {structured.action_plan.length > 0 && (
              <section>
                <h3 className="text-[15px] font-bold mb-2.5 text-[#0F172A]">三、管理层整改行动计划</h3>
                <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                  <table className="w-full text-xs border-collapse">
                    <thead className="bg-[#F8FAFC] text-[#64748B]">
                      <tr>
                        <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">编号</th>
                        <th className="px-3 py-2.5 text-left font-medium">控制缺陷</th>
                        <th className="px-3 py-2.5 text-left font-medium">责任岗位</th>
                        <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">完成时限</th>
                        <th className="px-3 py-2.5 text-left font-medium whitespace-nowrap">复核状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {structured.action_plan.map((item) => {
                        const fd = structured.findings.find((f) => f.finding_id === item.finding_id);
                        const status = summarizeLiveReviewStatus(fd?.alert_ids || [], alertsAll);
                        return (
                          <tr
                            key={item.finding_id}
                            onClick={() => {
                              const obs = fd?.observation_rows?.[0];
                              const obsVids = Array.isArray(obs?.voucher_ids) ? obs.voucher_ids : [];
                              const vid = String(obsVids[0] || obs?.voucher_id || fd?.voucher_ids?.[0] || '');
                              if (vid) onSelectVoucher(vid);
                            }}
                            className="border-t border-[#F1F5F9] hover:bg-[#EFF6FF] cursor-pointer transition-colors"
                          >
                            <td className="px-3 py-2.5 font-mono text-[#0057FF] whitespace-nowrap">{item.finding_id}</td>
                            <td className="px-3 py-2.5 text-[#0F172A]">{item.title}</td>
                            <td className="px-3 py-2.5 text-[#64748B]">{item.owner}</td>
                            <td className="px-3 py-2.5 text-[#64748B] whitespace-nowrap">{item.due_date}</td>
                            <td className="px-3 py-2.5 text-[#475569] whitespace-nowrap">{status}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            <section>
              <h3 className="text-[15px] font-bold mb-2 text-[#0F172A]">四、审计范围与固有局限性</h3>
              <ul className="list-disc pl-5 text-xs text-[#475569] space-y-1 mb-2">
                {structured.positive_observations.map((p, i) => (
                  <li key={i}>{p}</li>
                ))}
              </ul>
              <p className="text-xs text-[#64748B] leading-6">{structured.scope_and_limitations}</p>
            </section>

            {report.report_markdown && (
              <details className="border-t border-[#E2E8F0] pt-4">
                <summary className="text-xs font-medium text-[#64748B] hover:text-[#0057FF] cursor-pointer select-none">
                  查看完整报告原文（Markdown）
                </summary>
                <pre className="mt-3 p-4 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0] whitespace-pre-wrap text-xs text-[#334155] font-sans leading-6 overflow-x-auto">
                  {report.report_markdown}
                </pre>
              </details>
            )}
          </div>
        ) : (
          <pre className="whitespace-pre-wrap text-sm text-[#0F172A] font-sans leading-7">
            {report.report_markdown}
          </pre>
        )}
      </div>

      {/* 右栏：支持性审计证据索引（分页渲染，杜绝万行级 DOM 膨胀） */}
      <div className="lg-card col-span-4 overflow-hidden">
        <div className="px-4 py-3.5 border-b border-[#E2E8F0] flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-[#0F172A]">支持性证据索引</h3>
          <span className="text-xs text-[#94A3B8] tabular-nums">{evidenceRefs.length} 项</span>
        </div>
        <div className="max-h-[640px] overflow-y-auto divide-y divide-[#F1F5F9]">
          {evidenceRefs.length === 0 ? (
            <div className="py-10 text-center text-xs text-[#94A3B8]">无异常证据</div>
          ) : (
            pagedEvidenceRefs.map((ref, idx) => {
              const meta = getRuleMeta(ref.rule_name);
              const firstVid = ref.voucher_ids[0];
              return (
                <div
                  key={`${evPage}-${idx}`}
                  onClick={() => firstVid && onSelectVoucher(firstVid)}
                  className={`px-4 py-3 text-xs transition-colors ${
                    firstVid ? 'hover:bg-[#EFF6FF] cursor-pointer' : ''
                  }`}
                >
                  <div className="font-medium text-[#0F172A] mb-1">{meta.label}</div>
                  <div className="text-[#64748B] leading-relaxed mb-1">{ref.summary}</div>
                  <div className="font-mono text-[11px] text-[#0057FF] tabular-nums">
                    {ref.voucher_ids.join('、')} · 第 {ref.row_numbers.join('、')} 行
                  </div>
                </div>
              );
            })
          )}
        </div>
        {evidenceRefs.length > evPageSize && (
          <PaginationBar
            total={evidenceRefs.length}
            page={evPage}
            pageSize={evPageSize}
            onPageChange={setEvPage}
            onPageSizeChange={setEvPageSize}
          />
        )}
      </div>
    </div>
  );
}
