import * as XLSX from 'xlsx';

export function downloadExpenseTemplateXlsx(): void {
  const rows = [
    ['voucher_id', 'expense_date', 'department', 'category', 'vendor', 'amount', 'note'],
    ['V2026-0001', '2026-03-05', '销售部', '差旅住宿', '携程商旅', 1280.0, '客户拜访住宿费'],
    ['V2026-0002', '2026-03-06', '行政部', '办公用品', '得力办公', 360.5, '打印纸及耗材采购'],
  ];
  const ws = XLSX.utils.aoa_to_sheet(rows);
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, '费用明细导入模板');
  XLSX.writeFile(wb, 'ledgerguard_expense_template.xlsx');
}

export function downloadBankTemplateXlsx(): void {
  const rows = [
    ['bank_tx_id', 'tx_date', 'counterparty', 'amount', 'ref_voucher_id', 'memo'],
    ['BNK-20260305-001', '2026-03-05', '携程商旅', 1280.0, 'V2026-0001', '对公转账-差旅费'],
    ['BNK-20260308-002', '2026-03-08', '得力办公', 360.5, '', '银联代付清算'],
  ];
  const ws = XLSX.utils.aoa_to_sheet(rows);
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, '银行对账单导入模板');
  XLSX.writeFile(wb, 'ledgerguard_bank_template.xlsx');
}
