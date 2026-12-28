import type {
  AlertItem,
  ExpenseRecordItem,
  ReconciliationItem,
  ReconciliationResponse,
  ReviewStatus,
  VoucherQueueItem,
} from '../types';

export const RULE_META: Record<string, { label: string; severity: 'HIGH' | 'MEDIUM' }> = {
  duplicate_claims: { label: '重复入账与报销', severity: 'HIGH' },
  amount_outliers: { label: '大额异常波动', severity: 'HIGH' },
  keyword_red_flags: { label: '摘要异常关键词', severity: 'HIGH' },
  split_approvals: { label: '同日拆分规避审批', severity: 'MEDIUM' },
  split_approvals_window: { label: '跨日拆分规避审批', severity: 'MEDIUM' },
  near_threshold: { label: '卡线规避审批', severity: 'MEDIUM' },
  timing_anomalies: { label: '非工作日及截止期异常', severity: 'MEDIUM' },
};

const RULE_WEIGHTS: Record<string, number> = {
  duplicate_claims: 45,
  keyword_red_flags: 40,
  split_approvals: 35,
  split_approvals_window: 35,
  near_threshold: 30,
  amount_outliers: 30,
  timing_anomalies: 20,
};

export function getRuleMeta(ruleName: string): { label: string; severity: 'HIGH' | 'MEDIUM' } {
  return RULE_META[ruleName] ?? { label: ruleName || '未分类事项', severity: 'MEDIUM' };
}

export function yuanToCents(val: string | number | undefined | null): number {
  if (val === undefined || val === null || val === '') return 0;
  const cleaned = String(val).replace(/,/g, '').trim();
  const neg = cleaned.startsWith('-');
  const abs = neg ? cleaned.slice(1) : cleaned;
  const [intPart = '0', fracPart = ''] = abs.split('.');
  const frac = (fracPart + '00').slice(0, 2);
  const cents = Number(intPart || '0') * 100 + Number(frac || '0');
  if (!Number.isFinite(cents)) return 0;
  return neg ? -cents : cents;
}

export function centsToFormatted(cents: number): string {
  const neg = cents < 0;
  const abs = Math.abs(Math.round(cents));
  const intPart = Math.floor(abs / 100).toLocaleString('zh-CN');
  const fracPart = String(abs % 100).padStart(2, '0');
  return `${neg ? '-' : ''}¥${intPart}.${fracPart}`;
}

export function splitAmountParts(centsOrYuan: number | string, isCents = true): {
  sign: string;
  integer: string;
  decimal: string;
} {
  const cents = isCents ? Math.round(Number(centsOrYuan)) : yuanToCents(centsOrYuan);
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  return {
    sign,
    integer: Math.floor(abs / 100).toLocaleString('zh-CN'),
    decimal: '.' + String(abs % 100).padStart(2, '0'),
  };
}

export function formatShortTimestamp(raw: string): string {
  if (!raw) return '—';
  const normalized = raw.replace('T', ' ');
  return normalized.slice(0, 16);
}

export function extractAlertVoucherIds(alert: AlertItem): string[] {
  const d = alert.details || {};
  if (Array.isArray(d.voucher_ids)) return d.voucher_ids.map(String).filter(Boolean);
  if (d.voucher_id) return [String(d.voucher_id)];
  return [];
}

export function extractAlertRowNumbers(alert: AlertItem): number[] {
  const d = alert.details || {};
  if (Array.isArray(d.row_numbers)) return d.row_numbers.map(Number).filter(Number.isFinite);
  if (d.row_number !== undefined) return [Number(d.row_number)].filter(Number.isFinite);
  return [];
}

export function summarizeLiveReviewStatus(
  alertIds: number[],
  alertsAll: AlertItem[]
): string {
  if (!alertIds.length) return '待复核';
  const idSet = new Set(alertIds);
  const matched = alertsAll.filter((a) => idSet.has(a.id));
  if (!matched.length) return '待复核';
  const confirmed = matched.filter((a) => a.review_status === 'CONFIRMED').length;
  const excluded = matched.filter((a) => a.review_status === 'FALSE_POSITIVE').length;
  const pending = matched.length - confirmed - excluded;
  if (pending === 0) return '已全部复核';
  if (confirmed === 0 && excluded === 0) return '待复核';
  const parts: string[] = [];
  if (confirmed > 0) parts.push(`确认为发现 ${confirmed}`);
  if (excluded > 0) parts.push(`已排除 ${excluded}`);
  if (pending > 0) parts.push(`待复核 ${pending}`);
  return parts.join(' / ');
}

export function buildVoucherQueue(
  expenses: ExpenseRecordItem[],
  alerts: AlertItem[],
  reconciliation: ReconciliationResponse | null
): VoucherQueueItem[] {
  const expsByVid = new Map<string, ExpenseRecordItem[]>();
  const expByKey = new Map<string, ExpenseRecordItem>();
  for (const e of expenses) {
    if (!e.voucher_id) continue;
    const list = expsByVid.get(e.voucher_id) || [];
    list.push(e);
    expsByVid.set(e.voucher_id, list);
    expByKey.set(`${e.voucher_id}#${e.row_number}`, e);
  }
  const reconByVid = new Map<string, ReconciliationItem>();
  if (reconciliation) {
    for (const r of reconciliation.items) {
      if (r.voucher_id) {
        const existing = reconByVid.get(r.voucher_id);
        // 若同一凭证存在多条对账项，优先展示异常项（BOOK_ONLY / AMOUNT_MISMATCH）
        if (
          !existing ||
          (existing.match_status === 'MATCHED' && r.match_status !== 'MATCHED')
        ) {
          reconByVid.set(r.voucher_id, r);
        }
      }
    }
  }

  const alertsByVid = new Map<string, AlertItem[]>();
  for (const a of alerts) {
    const vids = Array.from(new Set(extractAlertVoucherIds(a)));
    for (const v of vids) {
      const list = alertsByVid.get(v) || [];
      list.push(a);
      alertsByVid.set(v, list);
    }
  }

  const queue: VoucherQueueItem[] = [];
  for (const [vid, vAlerts] of alertsByVid.entries()) {
    const allVoucherExps = expsByVid.get(vid) || [];
    const matchedRowsMap = new Map<number, ExpenseRecordItem>();

    for (const a of vAlerts) {
      const aVids = extractAlertVoucherIds(a);
      const aRows = extractAlertRowNumbers(a);
      let foundForAlert = false;
      if (aVids.length === aRows.length && aRows.length > 0) {
        for (let idx = 0; idx < aVids.length; idx++) {
          if (aVids[idx] !== vid) continue;
          const hit = expByKey.get(`${vid}#${aRows[idx]}`);
          if (hit) {
            matchedRowsMap.set(hit.row_number, hit);
            foundForAlert = true;
          }
        }
      } else if (aRows.length > 0) {
        const rowSet = new Set(aRows);
        for (const candidate of allVoucherExps) {
          if (rowSet.has(candidate.row_number)) {
            matchedRowsMap.set(candidate.row_number, candidate);
            foundForAlert = true;
          }
        }
      }
      if (!foundForAlert) {
        for (const candidate of allVoucherExps) {
          matchedRowsMap.set(candidate.row_number, candidate);
        }
      }
    }

    const matchedRows = Array.from(matchedRowsMap.values()).sort(
      (a, b) => a.row_number - b.row_number
    );
    const exp = matchedRows[0] || allVoucherExps[0];
    const amountCents = matchedRows.reduce(
      (sum, row) => sum + (row.amount_cents ?? yuanToCents(row.amount)),
      0
    );

    const uniqueRules: string[] = [];
    const ruleLabels: string[] = [];
    const explainTags: string[] = [];
    const vendorsInvolved = new Set<string>();
    const statuses: ReviewStatus[] = [];

    if (allVoucherExps.length >= 2) {
      explainTags.push(
        matchedRows.length < allVoucherExps.length
          ? `多行分录（凭证共 ${allVoucherExps.length} 行，涉疑 ${matchedRows.length} 行）`
          : `多行分录（共 ${allVoucherExps.length} 行合计）`
      );
    }

    for (const a of vAlerts) {
      if (!uniqueRules.includes(a.rule_name)) {
        uniqueRules.push(a.rule_name);
        ruleLabels.push(getRuleMeta(a.rule_name).label);
      }
      statuses.push(a.review_status || 'PENDING');
      const d = (a.details || {}) as Record<string, unknown>;
      const grp = (d.group || {}) as Record<string, unknown>;
      const vInv = (d.vendors_involved || grp.vendors_involved) as unknown;
      const canon = (d.canonical_vendor || grp.vendor) as string | undefined;
      if (Array.isArray(vInv) && vInv.length >= 2) {
        vInv.forEach((x) => vendorsInvolved.add(String(x)));
        explainTags.push(`往来单位归并：${vInv.join(' / ')}${canon ? ` → ${canon}` : ''}`);
      }
      if (d.method === 'log_iqr' && d.upper_bound !== undefined) {
        explainTags.push(`稳健统计参考阈值 ${centsToFormatted(yuanToCents(String(d.upper_bound)))}`);
      }
    }

    const baseScore = uniqueRules.reduce((s, r) => s + (RULE_WEIGHTS[r] ?? 20), 0);
    const synergy = uniqueRules.length >= 2 ? 15 * (uniqueRules.length - 1) : 0;
    const reconItem = reconByVid.get(vid) || null;
    const reconBonus =
      reconItem && (reconItem.match_status === 'BOOK_ONLY' || reconItem.match_status === 'AMOUNT_MISMATCH')
        ? 20
        : 0;
    const finalScore = Math.min(100, baseScore + synergy + reconBonus);
    const riskLevel: 'HIGH' | 'MEDIUM' = finalScore >= 45 ? 'HIGH' : 'MEDIUM';

    let reviewStatus: ReviewStatus = 'PENDING';
    if (statuses.includes('PENDING')) reviewStatus = 'PENDING';
    else if (statuses.includes('CONFIRMED')) reviewStatus = 'CONFIRMED';
    else reviewStatus = 'FALSE_POSITIVE';

    const firstD = (vAlerts[0]?.details || {}) as Record<string, unknown>;
    const firstGrp = (firstD.group || {}) as Record<string, unknown>;
    const rowNumbers = extractAlertRowNumbers(vAlerts[0]);
    const distinctDepts = Array.from(
      new Set(matchedRows.map((r) => r.department).filter(Boolean))
    );
    const distinctCats = Array.from(
      new Set(matchedRows.map((r) => r.category).filter(Boolean))
    );
    const distinctVendors = Array.from(
      new Set(matchedRows.map((r) => r.vendor).filter(Boolean))
    );
    const vendorName =
      distinctVendors.join(' / ') ||
      exp?.vendor ||
      String(firstD.vendor || firstGrp.vendor || '—');
    for (const vn of distinctVendors) vendorsInvolved.add(vn);
    if (vendorName && vendorName !== '—' && !distinctVendors.length) {
      vendorsInvolved.add(vendorName);
    }

    queue.push({
      voucher_id: vid,
      risk_score: finalScore,
      risk_level: riskLevel,
      amount_cents: amountCents,
      amount_str: centsToFormatted(amountCents),
      department:
        distinctDepts.join(' / ') ||
        exp?.department ||
        String(firstD.department || firstGrp.department || '—'),
      category: distinctCats.join(' / ') || exp?.category || String(firstD.category || '—'),
      vendor: vendorName,
      expense_date: exp?.expense_date || String(firstD.expense_date || '—'),
      row_number: exp?.row_number ?? (rowNumbers[0] ?? '—'),
      note:
        matchedRows.length > 1
          ? matchedRows
              .map((r) => r.note)
              .filter(Boolean)
              .slice(0, 2)
              .join('；')
          : exp?.note || '',
      rules_hit: uniqueRules,
      rule_labels: ruleLabels,
      alerts: vAlerts,
      review_status: reviewStatus,
      recon_item: reconItem,
      explain_tags: Array.from(new Set(explainTags)),
      vendors_involved: Array.from(vendorsInvolved),
    });
  }

  queue.sort((a, b) => b.risk_score - a.risk_score || b.amount_cents - a.amount_cents);
  return queue;
}

export function groupConsolidatedPayments(items: ReconciliationItem[]): Array<{
  bank_tx_id: string;
  tx_date: string;
  counterparty: string;
  total_bank_cents: number;
  total_book_cents: number;
  expenses: ReconciliationItem[];
}> {
  const byTx = new Map<string, ReconciliationItem[]>();
  for (const it of items) {
    if (it.match_status === 'MATCHED' && it.bank_tx_id) {
      const list = byTx.get(it.bank_tx_id) || [];
      list.push(it);
      byTx.set(it.bank_tx_id, list);
    }
  }
  const groups: Array<{
    bank_tx_id: string;
    tx_date: string;
    counterparty: string;
    total_bank_cents: number;
    total_book_cents: number;
    expenses: ReconciliationItem[];
  }> = [];
  for (const [btx, list] of byTx.entries()) {
    if (list.length >= 2) {
      groups.push({
        bank_tx_id: btx,
        tx_date: list[0].tx_date || '—',
        counterparty: list[0].counterparty || list[0].vendor || '—',
        total_bank_cents: list.reduce((s, x) => s + yuanToCents(x.bank_amount), 0),
        total_book_cents: list.reduce((s, x) => s + yuanToCents(x.book_amount), 0),
        expenses: list,
      });
    }
  }
  return groups;
}
