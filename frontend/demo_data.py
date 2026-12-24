"""一键演示账单数据提供器（v0.5）：不依赖后端 src/。"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_CSV_PATH = PROJECT_ROOT / "data" / "sample_expenses.csv"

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


def get_demo_csv_bytes() -> tuple[str, bytes]:
    """返回 (文件名, CSV UTF-8-SIG 字节流)，优先读取 data/sample_expenses.csv。"""
    if SAMPLE_CSV_PATH.exists():
        return SAMPLE_CSV_PATH.name, SAMPLE_CSV_PATH.read_bytes()
    return "demo_expenses.csv", _FALLBACK_DEMO_CSV.encode("utf-8-sig")
