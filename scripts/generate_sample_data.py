"""生成 LedgerGuard 模拟企业费用报销流水（200 条）并埋入 4 类审计地雷。

仅使用 Python 标准库，运行后会输出：
1. data/sample_expenses.csv（UTF-8 with BOM，Excel 双击打开不乱码）
2. 终端打印完整的“埋雷清单”（含具体凭证号和 CSV 行号）
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

RANDOM_SEED = 42
TOTAL_RECORDS = 200

# 项目根目录与输出路径
PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_CSV = PROJECT_ROOT / "data" / "sample_expenses.csv"

DEPARTMENTS = ["销售部", "研发部", "市场部", "运营部", "行政部", "财务部"]

# 每个费用类别对应的：(日常金额下限, 日常金额上限, 常见供应商列表, 常见备注列表)
CATEGORY_CONFIG = {
    "办公用品": (
        40,
        450,
        ["得力办公", "晨光文具", "京东企业购", "齐心办公"],
        ["日常文具采购", "打印纸与耗材", "办公桌面用品", "会议白板笔采购"],
    ),
    "市内交通": (
        20,
        180,
        ["滴滴出行", "高德打车", "首汽约车", "地铁公交充值"],
        ["拜访客户打车费", "加班夜间打车", "外出办事交通费", "市区通勤报销"],
    ),
    "差旅住宿": (
        320,
        1800,
        ["携程商旅", "华住集团", "亚朵酒店", "如家商旅"],
        ["出差酒店住宿", "外地项目驻场住宿", "客户现场支持差旅", "季度巡检住宿费"],
    ),
    "团队餐饮": (
        180,
        1200,
        ["海底捞餐饮", "外婆家餐饮", "美团企业版", "西贝莜面村"],
        ["部门月度团建聚餐", "项目上线庆功餐", "客户商务工作餐", "加班工作晚餐"],
    ),
    "云与软件服务": (
        150,
        2400,
        ["阿里云计算", "腾讯云服务", "金山办公", "飞书企业版"],
        ["测试环境服务器月费", "企业邮箱续费", "办公软件订阅", "域名与证书续费"],
    ),
    "快递物流": (
        15,
        260,
        ["顺丰速运", "京东物流", "圆通速递", "德邦快递"],
        ["合同文件寄送", "样品快递费", "设备寄回运费", "发票邮寄费"],
    ),
}

FIELDNAMES = [
    "voucher_id",
    "expense_date",
    "department",
    "category",
    "vendor",
    "amount",
    "note",
]


def random_date_in_q1_2026(rng: random.Random) -> str:
    """在 2026-01-01 至 2026-03-31 之间随机生成一个日期字符串。"""
    start = date(2026, 1, 1)
    offset = rng.randint(0, 89)
    return (start + timedelta(days=offset)).isoformat()


def build_planted_anomalies() -> list[dict]:
    """构造 4 类共 22 条审计地雷记录（带内部标签用于打印埋雷清单，不写入 CSV）。"""
    records: list[dict] = []

    # 1. 5 组完全重复的报销单据（同金额、同供应商、同日期），每组 2 条，共 10 条
    duplicate_specs = [
        ("DUP-1", "2026-01-12", "销售部", "差旅住宿", "携程商旅", "1280.00", "华东客户拜访住宿"),
        ("DUP-2", "2026-01-25", "市场部", "团队餐饮", "海底捞餐饮", "865.50", "渠道伙伴商务接待"),
        ("DUP-3", "2026-02-08", "研发部", "云与软件服务", "阿里云计算", "1560.00", "测试集群按月续费"),
        ("DUP-4", "2026-02-19", "行政部", "办公用品", "京东企业购", "398.00", "会议室耗材采购"),
        ("DUP-5", "2026-03-06", "运营部", "快递物流", "顺丰速运", "142.00", "活动物料加急寄送"),
    ]
    for group_id, exp_date, dept, cat, vendor, amt, note in duplicate_specs:
        for idx in (1, 2):
            records.append(
                {
                    "expense_date": exp_date,
                    "department": dept,
                    "category": cat,
                    "vendor": vendor,
                    "amount": amt,
                    "note": note,
                    "_mine_type": "duplicate",
                    "_mine_group": group_id,
                    "_mine_desc": f"第 {idx} 笔（同日期/同供应商/同金额重复）",
                }
            )

    # 2. 3 条金额缺失或为负数的异常脏数据
    dirty_specs = [
        ("DIRTY-1", "2026-01-18", "行政部", "办公用品", "晨光文具", "", "日常文具补货（金额漏填）"),
        ("DIRTY-2", "2026-02-11", "销售部", "市内交通", "滴滴出行", "-168.50", "拜访客户打车（金额误录负数）"),
        ("DIRTY-3", "2026-03-14", "财务部", "快递物流", "顺丰速运", "-520.00", "档案寄送费（负数脏数据）"),
    ]
    for group_id, exp_date, dept, cat, vendor, amt, note in dirty_specs:
        desc = "金额缺失（空值）" if amt == "" else f"金额为负数（{amt}）"
        records.append(
            {
                "expense_date": exp_date,
                "department": dept,
                "category": cat,
                "vendor": vendor,
                "amount": amt,
                "note": note,
                "_mine_type": "dirty_amount",
                "_mine_group": group_id,
                "_mine_desc": desc,
            }
        )

    # 3. 3 条远高于该类别日常水平的异常大额尖峰
    spike_specs = [
        ("SPIKE-1", "2026-01-29", "行政部", "办公用品", "得力办公", "28600.00", "办公耗材批量采购"),
        ("SPIKE-2", "2026-02-22", "销售部", "市内交通", "首汽约车", "9850.00", "市区高频用车结算"),
        ("SPIKE-3", "2026-03-19", "市场部", "团队餐饮", "西贝莜面村", "36400.00", "大型客户答谢晚宴"),
    ]
    for group_id, exp_date, dept, cat, vendor, amt, note in spike_specs:
        low, high, _, _ = CATEGORY_CONFIG[cat]
        records.append(
            {
                "expense_date": exp_date,
                "department": dept,
                "category": cat,
                "vendor": vendor,
                "amount": amt,
                "note": note,
                "_mine_type": "high_spike",
                "_mine_group": group_id,
                "_mine_desc": f"{cat}日常区间 {low}~{high} 元，本笔飙升至 {amt} 元",
            }
        )

    # 4. 2 组同一天拆成多笔、恰好卡在 5000 元审批线下的疑似拆单（每组 3 笔，共 6 条）
    split_specs = [
        (
            "SPLIT-1",
            "2026-02-03",
            "市场部",
            "办公用品",
            "齐心办公",
            [("4950.00", "宣传物料采购-第一批"), ("4880.00", "宣传物料采购-第二批"), ("4920.00", "宣传物料采购-第三批")],
        ),
        (
            "SPLIT-2",
            "2026-03-11",
            "研发部",
            "云与软件服务",
            "腾讯云服务",
            [("4980.00", "算力资源充值-A"), ("4850.00", "算力资源充值-B"), ("4910.00", "算力资源充值-C")],
        ),
    ]
    for group_id, exp_date, dept, cat, vendor, items in split_specs:
        total = sum(float(a) for a, _ in items)
        for idx, (amt, note) in enumerate(items, start=1):
            records.append(
                {
                    "expense_date": exp_date,
                    "department": dept,
                    "category": cat,
                    "vendor": vendor,
                    "amount": amt,
                    "note": note,
                    "_mine_type": "split_invoice",
                    "_mine_group": group_id,
                    "_mine_desc": f"同日拆单第 {idx}/{len(items)} 笔（单笔 {amt} < 5000，同日合计 {total:.2f} 元）",
                }
            )

    return records


def build_normal_records(
    rng: random.Random,
    count: int,
    existing_keys: set[tuple[str, str, str]],
) -> list[dict]:
    """生成正常报销流水，并避开意外重复与审批线附近的拆单特征。"""
    categories = list(CATEGORY_CONFIG.keys())
    records: list[dict] = []

    while len(records) < count:
        cat = rng.choice(categories)
        low, high, vendors, notes = CATEGORY_CONFIG[cat]
        exp_date = random_date_in_q1_2026(rng)
        dept = rng.choice(DEPARTMENTS)
        vendor = rng.choice(vendors)
        amount_val = round(rng.uniform(low, high), 2)
        amount_str = f"{amount_val:.2f}"
        note = rng.choice(notes)

        key = (exp_date, vendor, amount_str)
        if key in existing_keys:
            continue
        existing_keys.add(key)

        records.append(
            {
                "expense_date": exp_date,
                "department": dept,
                "category": cat,
                "vendor": vendor,
                "amount": amount_str,
                "note": note,
                "_mine_type": None,
                "_mine_group": None,
                "_mine_desc": None,
            }
        )

    return records


def main() -> None:
    rng = random.Random(RANDOM_SEED)

    anomaly_records = build_planted_anomalies()
    existing_keys = {
        (r["expense_date"], r["vendor"], r["amount"])
        for r in anomaly_records
    }
    normal_count = TOTAL_RECORDS - len(anomaly_records)
    normal_records = build_normal_records(rng, normal_count, existing_keys)

    all_records = anomaly_records + normal_records
    rng.shuffle(all_records)
    # 按日期排序，模拟真实按时间归档的财务流水
    all_records.sort(key=lambda r: r["expense_date"])

    assert len(all_records) == TOTAL_RECORDS, f"预期 {TOTAL_RECORDS} 条，实际 {len(all_records)} 条"

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)

    # 写入 CSV 并记录每个地雷的最终凭证号与 CSV 行号（第 1 行为表头，数据从第 2 行开始）
    planted_report: dict[str, list[dict]] = {
        "duplicate": [],
        "dirty_amount": [],
        "high_spike": [],
        "split_invoice": [],
    }

    with OUTPUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        for idx, rec in enumerate(all_records, start=1):
            voucher_id = f"V2026-{idx:04d}"
            csv_row_num = idx + 1  # 第 1 行是表头
            writer.writerow(
                {
                    "voucher_id": voucher_id,
                    "expense_date": rec["expense_date"],
                    "department": rec["department"],
                    "category": rec["category"],
                    "vendor": rec["vendor"],
                    "amount": rec["amount"],
                    "note": rec["note"],
                }
            )
            if rec["_mine_type"] is not None:
                planted_report[rec["_mine_type"]].append(
                    {
                        "group": rec["_mine_group"],
                        "voucher_id": voucher_id,
                        "row_num": csv_row_num,
                        "date": rec["expense_date"],
                        "dept": rec["department"],
                        "cat": rec["category"],
                        "vendor": rec["vendor"],
                        "amount": rec["amount"] if rec["amount"] != "" else "<空值>",
                        "desc": rec["_mine_desc"],
                    }
                )

    # 在终端打印埋雷清单
    print("=" * 72)
    print(f"已成功生成 {TOTAL_RECORDS} 条模拟企业费用报销流水：{OUTPUT_CSV}")
    print("=" * 72)

    sections = [
        ("duplicate", "【地雷 1】5 组完全重复报销单据（同日期、同供应商、同金额）"),
        ("dirty_amount", "【地雷 2】3 条金额缺失或为负数的异常脏数据"),
        ("high_spike", "【地雷 3】3 条远高于该类别日常水平的异常大额尖峰"),
        ("split_invoice", "【地雷 4】2 组同日卡在 5000 元审批线下的疑似拆单"),
    ]

    for key, title in sections:
        print(f"\n{title}")
        items = sorted(planted_report[key], key=lambda x: (x["group"], x["row_num"]))
        for item in items:
            print(
                f"  - [{item['group']}] 凭证号: {item['voucher_id']} | "
                f"CSV 第 {item['row_num']:>3d} 行 | "
                f"{item['date']} | {item['dept']} | {item['cat']} | "
                f"{item['vendor']} | 金额: {item['amount']} | {item['desc']}"
            )

    print("\n" + "=" * 72)
    print(
        f"总计：{TOTAL_RECORDS} 条记录"
        f"（其中正常流水 {normal_count} 条，埋雷记录 {len(anomaly_records)} 条）"
    )
    print("=" * 72)


if __name__ == "__main__":
    main()
