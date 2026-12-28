import { useMemo } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { AlertTriangle, CheckCircle2, ClipboardCheck, ShieldAlert } from 'lucide-react';
import { AmountText } from '../components/AmountText';
import type {
  AlertItem,
  ExpenseRecordItem,
  SkippedProcedureItem,
  VoucherQueueItem,
} from '../types';
import {
  extractAlertRowNumbers,
  extractAlertVoucherIds,
  getRuleMeta,
  yuanToCents,
} from '../utils/audit';

const DONUT_COLORS = ['#0057FF', '#F59E0B', '#38BDF8', '#EF4444', '#6366F1'];

export function OverviewPage({
  expenses,
  alerts,
  queue,
  dirtyCount,
  reversalPairCount,
  whitelistExemptCount = 0,
  skippedProcedures,
  onSelectVoucher,
  onJumpToRule,
}: {
  expenses: ExpenseRecordItem[];
  alerts: AlertItem[];
  queue: VoucherQueueItem[];
  dirtyCount: number;
  reversalPairCount: number;
  whitelistExemptCount?: number;
  skippedProcedures: SkippedProcedureItem[];
  onSelectVoucher: (voucherId: string) => void;
  onJumpToRule: (ruleName: string) => void;
}) {
  const totalCents = useMemo(
    () => expenses.reduce((s, e) => s + (e.amount_cents ?? yuanToCents(e.amount)), 0),
    [expenses]
  );
  const riskCents = useMemo(
    () => queue.reduce((s, q) => s + q.amount_cents, 0),
    [queue]
  );
  const riskRatio = totalCents > 0 ? ((riskCents / totalCents) * 100).toFixed(1) : '0.0';
  const pendingCount = alerts.filter((a) => a.review_status === 'PENDING').length;
  const reviewedCount = alerts.length - pendingCount;

  // 按日期构建双曲线面积图；支持一证多行分录精准归类，超过 60 个日期点自动按月聚合
  const trendData = useMemo(() => {
    const flaggedRowKeys = new Set<string>();
    const flaggedWholeVids = new Set<string>();
    for (const a of alerts) {
      const aVids = extractAlertVoucherIds(a);
      const aRows = extractAlertRowNumbers(a);
      if (aVids.length === aRows.length && aRows.length > 0) {
        for (let i = 0; i < aVids.length; i++) {
          flaggedRowKeys.add(`${aVids[i]}#${aRows[i]}`);
        }
      } else if (aRows.length > 0) {
        for (const v of aVids) {
          for (const rn of aRows) flaggedRowKeys.add(`${v}#${rn}`);
        }
      } else {
        for (const v of aVids) flaggedWholeVids.add(v);
      }
    }
    const hasRealDates = expenses.some(
      (e) => e.expense_date && !e.expense_date.startsWith('1970-01-01')
    );
    const dayMap = new Map<string, { date: string; normal: number; risk: number }>();
    for (const e of expenses) {
      const dt = e.expense_date || '未知';
      if (hasRealDates && dt.startsWith('1970-01-01')) continue;
      const cur = dayMap.get(dt) || { date: dt, normal: 0, risk: 0 };
      const yuan = (e.amount_cents ?? yuanToCents(e.amount)) / 100;
      const isRiskRow =
        flaggedRowKeys.has(`${e.voucher_id}#${e.row_number}`) ||
        flaggedWholeVids.has(e.voucher_id);
      if (isRiskRow) cur.risk += yuan;
      else cur.normal += yuan;
      dayMap.set(dt, cur);
    }
    if (dayMap.size > 60) {
      const monthMap = new Map<string, { date: string; normal: number; risk: number }>();
      for (const d of dayMap.values()) {
        const ym = d.date.length >= 7 ? d.date.slice(0, 7) : d.date;
        const cur = monthMap.get(ym) || { date: ym, normal: 0, risk: 0 };
        cur.normal += d.normal;
        cur.risk += d.risk;
        monthMap.set(ym, cur);
      }
      return Array.from(monthMap.values())
        .sort((a, b) => a.date.localeCompare(b.date))
        .map((d) => ({
          date: d.date,
          normal: Number(d.normal.toFixed(2)),
          risk: Number(d.risk.toFixed(2)),
        }));
    }
    return Array.from(dayMap.values())
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((d) => ({
        date: d.date.slice(5),
        normal: Number(d.normal.toFixed(2)),
        risk: Number(d.risk.toFixed(2)),
      }));
  }, [expenses, alerts]);

  // 粗环甜甜圈图 + 复核推进进度卡栈
  const ruleStats = useMemo(() => {
    const map = new Map<
      string,
      { ruleName: string; label: string; total: number; reviewed: number }
    >();
    for (const a of alerts) {
      const meta = getRuleMeta(a.rule_name);
      const cur = map.get(a.rule_name) || {
        ruleName: a.rule_name,
        label: meta.label,
        total: 0,
        reviewed: 0,
      };
      cur.total += 1;
      if (a.review_status !== 'PENDING') cur.reviewed += 1;
      map.set(a.rule_name, cur);
    }
    return Array.from(map.values()).sort((a, b) => b.total - a.total);
  }, [alerts]);

  const topSix = useMemo(
    () =>
      [...queue]
        .sort((a, b) => b.risk_score - a.risk_score || b.amount_cents - a.amount_cents)
        .slice(0, 6),
    [queue]
  );

  return (
    <div className="space-y-5">
      {skippedProcedures.length > 0 && (
        <div className="px-4 py-2.5 bg-[#FFFBEB] border border-[#FDE68A] rounded-xl text-xs text-[#B45309]">
          因原始表缺少部分非核心列，已跳过：
          {skippedProcedures.map((sp) => `${sp.procedure}（${sp.reason}）`).join('；')}
        </div>
      )}

      {/* 顶部 4 张轻盈 KPI 卡片（图标与标题同行，杜绝大额千万级数字与图标重叠） */}
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="lg-card p-4 xl:p-5 min-w-0 flex flex-col justify-between">
          <div className="flex items-center justify-between gap-2 mb-2.5">
            <span className="text-xs font-medium text-[#64748B]">审计总体金额</span>
            <span className="w-8 h-8 rounded-xl bg-[#EBF2FF] text-[#0057FF] flex items-center justify-center shrink-0">
              <CheckCircle2 className="w-4 h-4" />
            </span>
          </div>
          <AmountText
            cents={totalCents}
            large
            className="block whitespace-nowrap"
          />
          <div className="text-[11px] text-[#94A3B8] mt-1.5 tabular-nums">
            {expenses.length.toLocaleString('zh-CN')} 笔有效样本
          </div>
        </div>

        <div className="lg-card p-4 xl:p-5 min-w-0 flex flex-col justify-between">
          <div className="flex items-center justify-between gap-2 mb-2.5">
            <span className="text-xs font-medium text-[#64748B]">例外事项金额</span>
            <span className="w-8 h-8 rounded-xl bg-[#FEF2F2] text-[#EF4444] flex items-center justify-center shrink-0">
              <ShieldAlert className="w-4 h-4" />
            </span>
          </div>
          <AmountText
            cents={riskCents}
            large
            tone={riskCents > 0 ? 'danger' : 'default'}
            className="block whitespace-nowrap"
          />
          <div className="text-[11px] text-[#94A3B8] mt-1.5 tabular-nums">
            占总体 {riskRatio}%
          </div>
        </div>

        <div className="lg-card p-4 xl:p-5 min-w-0 flex flex-col justify-between">
          <div className="flex items-center justify-between gap-2 mb-2.5">
            <span className="text-xs font-medium text-[#64748B]">待复核疑点</span>
            <span className="w-8 h-8 rounded-xl bg-[#FFFBEB] text-[#F59E0B] flex items-center justify-center shrink-0">
              <ClipboardCheck className="w-4 h-4" />
            </span>
          </div>
          <div
            className={`text-[24px] leading-none font-bold tabular-nums ${
              pendingCount > 0 ? 'text-[#D97706]' : 'text-[#0F172A]'
            }`}
          >
            {pendingCount}
            <span className="text-sm font-normal text-[#94A3B8] ml-1">项</span>
          </div>
          <div className="text-[11px] text-[#94A3B8] mt-1.5 tabular-nums">
            已复核 {reviewedCount} / {alerts.length}
            {whitelistExemptCount > 0 ? ` · 白名单豁免 ${whitelistExemptCount} 笔` : ''}
          </div>
        </div>

        <div className="lg-card p-4 xl:p-5 min-w-0 flex flex-col justify-between">
          <div className="flex items-center justify-between gap-2 mb-2.5">
            <span className="text-xs font-medium text-[#64748B]">完整性剔除</span>
            <span className="w-8 h-8 rounded-xl bg-[#F1F5F9] text-[#64748B] flex items-center justify-center shrink-0">
              <AlertTriangle className="w-4 h-4" />
            </span>
          </div>
          <div className="text-[24px] leading-none font-bold tabular-nums text-[#0F172A]">
            {dirtyCount}
            <span className="text-sm font-normal text-[#94A3B8] ml-1">条</span>
          </div>
          <div className="text-[11px] text-[#94A3B8] mt-1.5 tabular-nums">
            {reversalPairCount > 0 ? `含 ${reversalPairCount} 组红字对冲` : '数据校验完成'}
          </div>
        </div>
      </div>

      {/* 中部 8:4 双图区 */}
      <div className="grid grid-cols-12 gap-4">
        <div className="lg-card col-span-8 p-5">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-[15px] font-semibold text-[#0F172A]">费用与例外趋势</h3>
            <div className="flex items-center gap-4 text-xs text-[#64748B]">
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-full bg-[#0057FF]" />
                正常支出
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-full bg-[#F59E0B]" />
                例外金额
              </span>
            </div>
          </div>
          <div className="h-[250px]">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={trendData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <defs>
                  <linearGradient id="lgBlueArea" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#0057FF" stopOpacity={0.22} />
                    <stop offset="95%" stopColor="#0057FF" stopOpacity={0.01} />
                  </linearGradient>
                  <linearGradient id="lgAmberArea" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#F59E0B" stopOpacity={0.24} />
                    <stop offset="95%" stopColor="#F59E0B" stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#EDF2F7" />
                <XAxis
                  dataKey="date"
                  minTickGap={24}
                  tick={{ fill: '#94A3B8', fontSize: 10.5 }}
                  axisLine={{ stroke: '#E5EBF5' }}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fill: '#94A3B8', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v) => {
                    const num = Number(v);
                    if (!Number.isFinite(num) || num === 0) return '¥0';
                    if (Math.abs(num) >= 10000) return `¥${(num / 10000).toFixed(1)}万`;
                    if (Math.abs(num) >= 1000) return `¥${(num / 1000).toFixed(1)}k`;
                    return `¥${Math.round(num)}`;
                  }}
                />
                <Tooltip
                  formatter={(v: number, name: string) => [
                    `¥${Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`,
                    name === 'normal' ? '正常支出' : '例外金额',
                  ]}
                  contentStyle={{
                    backgroundColor: '#0057FF',
                    border: 'none',
                    borderRadius: 12,
                    color: '#FFFFFF',
                    fontSize: 12,
                    boxShadow: '0 8px 20px rgba(0, 87, 255, 0.25)',
                  }}
                  itemStyle={{ color: '#FFFFFF' }}
                  labelStyle={{ color: 'rgba(255,255,255,0.8)', marginBottom: 2 }}
                />
                <Area
                  type="monotone"
                  dataKey="normal"
                  stroke="#0057FF"
                  strokeWidth={2.2}
                  fill="url(#lgBlueArea)"
                  isAnimationActive={false}
                />
                <Area
                  type="monotone"
                  dataKey="risk"
                  stroke="#F59E0B"
                  strokeWidth={2.2}
                  fill="url(#lgAmberArea)"
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="lg-card col-span-4 p-5 flex flex-col">
          <h3 className="text-[15px] font-semibold text-[#0F172A] mb-2">例外事项分布</h3>
          {ruleStats.length === 0 ? (
            <div className="flex-1 flex items-center justify-center text-sm text-[#94A3B8]">
              未见例外事项
            </div>
          ) : (
            <div className="flex-1 flex flex-col justify-between">
              <div className="h-[158px] relative">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={ruleStats}
                      dataKey="total"
                      nameKey="label"
                      cx="50%"
                      cy="50%"
                      innerRadius={48}
                      outerRadius={68}
                      paddingAngle={2}
                      stroke="none"
                      isAnimationActive={false}
                    >
                      {ruleStats.map((_, i) => (
                        <Cell key={i} fill={DONUT_COLORS[i % DONUT_COLORS.length]} />
                      ))}
                    </Pie>
                    <Tooltip
                      formatter={(v: number) => [`${v} 项`, '命中']}
                      contentStyle={{
                        border: 'none',
                        borderRadius: 10,
                        fontSize: 12,
                        boxShadow: '0 6px 18px rgba(15,23,42,0.1)',
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
                <div className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none">
                  <span className="text-2xl font-bold text-[#0F172A] tabular-nums leading-none">
                    {alerts.length}
                  </span>
                  <span className="text-[11px] text-[#94A3B8] mt-1">总项数</span>
                </div>
              </div>
              <div className="space-y-1.5 mt-2">
                {ruleStats.map((rs, i) => {
                  const pct = alerts.length > 0 ? Math.round((rs.total / alerts.length) * 100) : 0;
                  return (
                    <div
                      key={rs.ruleName}
                      onClick={() => onJumpToRule(rs.ruleName)}
                      className="flex items-start justify-between gap-2 text-xs cursor-pointer hover:bg-[#F4F7FC] px-1.5 py-1 rounded-lg transition-colors"
                    >
                      <span className="inline-flex items-start gap-2 text-[#334155] min-w-0 leading-snug">
                        <span
                          className="w-2.5 h-2.5 rounded-full shrink-0 mt-0.5"
                          style={{ backgroundColor: DONUT_COLORS[i % DONUT_COLORS.length] }}
                        />
                        <span className="break-words">{rs.label}</span>
                      </span>
                      <span className="tabular-nums text-[#64748B] shrink-0 whitespace-nowrap">
                        {pct}% · {rs.total}项
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 底部 8:4 作业联动区 */}
      <div className="grid grid-cols-12 gap-4 items-start">
        <div className="lg-card col-span-8 p-5">
          <h3 className="text-[15px] font-semibold text-[#0F172A] mb-3.5">重点关注疑点</h3>
          {topSix.length === 0 ? (
            <div className="py-10 text-center text-sm text-[#94A3B8]">
              本批次未检出审计疑点
            </div>
          ) : (
            <div className="space-y-2.5">
              {topSix.map((item) => (
                <div
                  key={item.voucher_id}
                  onClick={() => onSelectVoucher(item.voucher_id)}
                  className="flex items-center justify-between gap-4 px-4 py-3 rounded-xl bg-[#F8FAFF] hover:bg-[#EBF2FF] cursor-pointer transition-colors"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-[#0F172A] tabular-nums whitespace-nowrap shrink-0">
                        {item.voucher_id}
                      </span>
                      {item.risk_level === 'HIGH' ? (
                        <span className="px-1.5 py-0.5 text-[11px] font-medium rounded-md bg-[#FEF2F2] text-[#DC2626] whitespace-nowrap shrink-0">
                          高风险
                        </span>
                      ) : (
                        <span className="px-1.5 py-0.5 text-[11px] font-medium rounded-md bg-[#FFFBEB] text-[#D97706] whitespace-nowrap shrink-0">
                          中风险
                        </span>
                      )}
                      <span className="text-xs text-[#64748B] truncate">
                        {item.vendor} · {item.department}
                      </span>
                    </div>
                    <div className="text-[11px] text-[#94A3B8] mt-1 truncate">
                      {item.rule_labels.join('、')}
                    </div>
                  </div>
                  <div className="text-right shrink-0">
                    <AmountText cents={item.amount_cents} className="font-semibold text-sm" />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="col-span-4 space-y-3">
          <div className="text-[15px] font-semibold text-[#0F172A] px-1">复核推进进度</div>
          {ruleStats.length === 0 ? (
            <div className="lg-card p-5 text-center text-xs text-[#94A3B8]">
              暂无待推进程序
            </div>
          ) : (
            ruleStats.slice(0, 4).map((rs, idx) => {
              const pct = rs.total > 0 ? Math.round((rs.reviewed / rs.total) * 100) : 100;
              const isPrimary = idx === 0;
              return (
                <div
                  key={rs.ruleName}
                  onClick={() => onJumpToRule(rs.ruleName)}
                  className={`p-4 rounded-2xl cursor-pointer transition-transform hover:-translate-y-0.5 ${
                    isPrimary
                      ? 'bg-[#0057FF] text-white shadow-[0_10px_24px_-6px_rgba(0,87,255,0.42)]'
                      : 'lg-card text-[#0F172A]'
                  }`}
                >
                  <div className="flex items-center justify-between text-xs mb-2">
                    <span className="font-semibold truncate pr-2">{rs.label}</span>
                    <span
                      className={`tabular-nums shrink-0 ${
                        isPrimary ? 'text-white/90' : 'text-[#64748B]'
                      }`}
                    >
                      {pct}%
                    </span>
                  </div>
                  <div
                    className={`w-full h-2 rounded-full overflow-hidden ${
                      isPrimary ? 'bg-white/25' : 'bg-[#EDF2F7]'
                    }`}
                  >
                    <div
                      className={`h-full rounded-full transition-all ${
                        isPrimary ? 'bg-[#FBBF24]' : 'bg-[#0057FF]'
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <div
                    className={`text-[11px] mt-2 tabular-nums ${
                      isPrimary ? 'text-white/80' : 'text-[#94A3B8]'
                    }`}
                  >
                    已复核 {rs.reviewed} / {rs.total} 项
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
