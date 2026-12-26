"""一键演示账单数据提供器（v0.5）：不依赖后端 src/。"""

from __future__ import annotations

import io
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_CSV_PATH = PROJECT_ROOT / "data" / "sample_expenses.csv"
SAMPLE_BANK_CSV_PATH = PROJECT_ROOT / "data" / "sample_bank_statements.csv"

_FALLBACK_DEMO_CSV = "\n".join(
    [
        "voucher_id,expense_date,department,category,vendor,amount,note",
        "D2026-0001,2026-01-05,行政部,办公用品,得力办公,120.00,日常文具",
        "D2026-0002,2026-01-06,行政部,办公用品,晨光文具,135.00,打印纸采购",
        "D2026-0003,2026-01-07,行政部,办公用品,得力办公,150.00,文件夹",
        "D2026-0004,2026-01-08,行政部,办公用品,晨光文具,140.00,签字笔",
        "D2026-0005,2026-01-09,行政部,办公用品,得力办公,,金额漏填脏数据",
        "D2026-0006,2026-01-10,行政部,办公用品,得力办公,18600.00,异常大额尖峰",
        "D2026-0007,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,客户拜访住宿",
        "D2026-0008,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,重复报销",
        "D2026-0009,2026-02-03,市场部,团队餐饮,西贝莜面村,4920.00,拆单批次1",
        "D2026-0010,2026-02-03,市场部,团队餐饮,西贝莜面村,4880.00,拆单批次2",
        "D2026-0011,2026-02-11,财务部,快递物流,顺丰速运,-168.50,负数脏数据",
    ]
)

_FALLBACK_DEMO_BANK_CSV = "\n".join(
    [
        "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo",
        "BNK-D001,2026-01-05,得力办公,120.00,D2026-0001,对公转账-日常文具",
        "BNK-D002,2026-01-08,晨光文具,135.00,,银联代付清算T+2",
        "BNK-D003,2026-01-07,得力办公,180.00,D2026-0003,实付金额差异",
        "BNK-D004,2026-01-12,携程商旅,1280.00,D2026-0007,仅支付1次暴露重复报销",
        "BNK-D005,2026-02-15,未知会所餐饮,3600.00,,疑似账外支出",
    ]
)


def get_demo_csv_bytes() -> tuple[str, bytes]:
    """返回 (文件名, CSV UTF-8-SIG 字节流)，优先读取 data/sample_expenses.csv。"""
    if SAMPLE_CSV_PATH.exists():
        return SAMPLE_CSV_PATH.name, SAMPLE_CSV_PATH.read_bytes()
    return "demo_expenses.csv", _FALLBACK_DEMO_CSV.encode("utf-8-sig")


def get_demo_bank_csv_bytes() -> tuple[str, bytes]:
    """返回 (文件名, 银行流水 CSV UTF-8-SIG 字节流)，优先读取 data/sample_bank_statements.csv。"""
    if SAMPLE_BANK_CSV_PATH.exists():
        return SAMPLE_BANK_CSV_PATH.name, SAMPLE_BANK_CSV_PATH.read_bytes()
    return "demo_bank_statements.csv", _FALLBACK_DEMO_BANK_CSV.encode("utf-8-sig")


def build_expense_template_xlsx_bytes() -> bytes:
    """纯内存生成费用明细表标准导入模板（.xlsx），包含标准列头与 2 行示例数据。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "费用明细导入模板"
    ws.append(["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"])
    ws.append(["V2026-0001", "2026-03-05", "销售部", "差旅住宿", "携程商旅", 1280.00, "客户拜访住宿费"])
    ws.append(["V2026-0002", "2026-03-06", "行政部", "办公用品", "得力办公", 360.50, "打印纸及耗材采购"])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def build_bank_template_xlsx_bytes() -> bytes:
    """纯内存生成银行对账单标准导入模板（.xlsx），包含标准列头与 2 行示例数据。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "银行对账单导入模板"
    ws.append(["bank_tx_id", "tx_date", "counterparty", "amount", "ref_voucher_id", "memo"])
    ws.append(["BNK-20260305-001", "2026-03-05", "携程商旅", 1280.00, "V2026-0001", "对公转账-差旅费"])
    ws.append(["BNK-20260308-002", "2026-03-08", "得力办公", 360.50, "", "银联代付清算"])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()
