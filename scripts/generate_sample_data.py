"""生成 LedgerGuard 模拟企业费用报销流水（200 条）并精准埋入高信噪比审计地雷。

校准原则（v2.1）：
1. 常规合法流水全部发生在工作日（周一至周五），且大额常规项避开月末最后 3 天，
   金额控制在稳态合理区间，杜绝正常数据制造海量误报噪音。
2. 精准埋入 8 类可验证审计地雷（默认 3 天窗口 + ¥500 门槛下总告警落在 15-22 项）：
   - 3 条脏数据（1 条金额缺失 + 2 条负数）
   - 5 组完全重复报销（工作日）
   - 2 组同日拆单 + 2 组跨 2-3 天拆单（工作日，且落在高均价类别避免刷爆 IQR）
   - 3 条远超类别日常水平的明显大额尖峰（工作日）
   - 3 笔周末/月末突击大额单据（>= ¥2000）
   - 2 笔摘要含敏感红旗词单据（工作日）
   - 3 笔低于 ¥500 的低额噪音（1 笔统计小尖峰 + 2 笔周末小额，用于演示 ¥500 重要性降噪）
"""

from __future__ import annotations

import calendar
import csv
import random
from datetime import date, timedelta
from pathlib import Path

RANDOM_SEED = 42
TOTAL_RECORDS = 200

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_CSV = PROJECT_ROOT / "data" / "sample_expenses.csv"

DEPARTMENTS = ["销售部", "研发部", "市场部", "运营部", "行政部", "财务部"]

# (常规下限, 常规上限, 常见供应商, 常见备注)
# 常规上限严格控制在稳态区间，确保常规流水本身不触发 IQR 尖峰或月末大额误报
CATEGORY_CONFIG = {
    "办公用品": (
        60,
        420,
        ["得力办公", "晨光文具", "京东企业购", "齐心办公"],
        ["日常文具采购", "打印纸与耗材", "办公桌面用品", "会议白板笔采购"],
    ),
    "市内交通": (
        25,
        160,
        ["滴滴出行", "高德打车", "首汽约车", "地铁公交充值"],
        ["拜访客户打车费", "加班夜间打车", "外出办事交通费", "市区通勤报销"],
    ),
    "差旅住宿": (
        500,
        1850,
        ["携程商旅", "华住集团", "亚朵酒店", "如家商旅"],
        ["出差酒店住宿", "外地项目驻场住宿", "客户现场支持差旅", "季度巡检住宿费"],
    ),
    "团队餐饮": (
        220,
        1150,
        ["海底捞餐饮", "外婆家餐饮", "美团企业版", "西贝莜面村"],
        ["部门月度团建聚餐", "项目上线庆功餐", "客户商务工作餐", "加班工作晚餐"],
    ),
    "云与软件服务": (
        800,
        3600,
        ["阿里云计算", "腾讯云服务", "金山办公", "飞书企业版"],
        ["测试环境服务器月费", "企业邮箱续费", "办公软件订阅", "域名与证书续费"],
    ),
    "快递物流": (
        25,
        240,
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

# 预先计算 2026 Q1 全部安全工作日（周一至周五，且避开每月最后 3 天以免高额常规云服务误触发期末突击）
_SAFE_WORKDAYS: list[str] = []
_ALL_WORKDAYS: list[str] = []
for _offset in range(90):
    _d = date(2026, 1, 1) + timedelta(days=_offset)
    if _d.weekday() < 5:
        _ALL_WORKDAYS.append(_d.isoformat())
        _last_day = calendar.monthrange(_d.year, _d.month)[1]
        if (_last_day - _d.day) >= 3:
            _SAFE_WORKDAYS.append(_d.isoformat())


def build_planted_anomalies() -> list[dict]:
    """构造 8 类精准可控的审计地雷记录（带内部标签用于打印埋雷清单，不写入 CSV）。"""
    records: list[dict] = []

    # 1. 5 组完全重复报销单据（全部落在安全工作日，每组 2 条，共 10 条）
    duplicate_specs = [
        ("DUP-1", "2026-01-12", "销售部", "差旅住宿", "携程商旅", "1280.00", "华东客户拜访住宿"),
        ("DUP-2", "2026-01-20", "市场部", "团队餐饮", "海底捞餐饮", "865.50", "渠道伙伴商务接待"),
        ("DUP-3", "2026-02-09", "研发部", "云与软件服务", "阿里云计算", "1560.00", "测试集群按月续费"),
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
        ("DIRTY-1", "2026-01-15", "行政部", "办公用品", "晨光文具", "", "日常文具补货（金额漏填）"),
        ("DIRTY-2", "2026-02-11", "销售部", "市内交通", "滴滴出行", "-168.50", "拜访客户打车（金额误录负数）"),
        ("DIRTY-3", "2026-03-13", "财务部", "快递物流", "顺丰速运", "-520.00", "档案寄送费（负数脏数据）"),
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

    # 3. 3 条远高于该类别日常水平的异常大额尖峰（全部落在安全工作日，不重叠时间异常）
    spike_specs = [
        ("SPIKE-1", "2026-01-22", "行政部", "办公用品", "得力办公", "28600.00", "办公耗材批量采购"),
        ("SPIKE-2", "2026-02-18", "销售部", "市内交通", "首汽约车", "9850.00", "市区高频用车结算"),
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

    # 4. 2 组同日卡在 5000 元审批线下的疑似拆单（落在云与软件服务，单笔 2600-4900 属于合理采购区间，避免无意义刷爆 IQR）
    split_specs = [
        (
            "SPLIT-1",
            "2026-02-03",
            "市场部",
            "云与软件服务",
            "阿里云计算",
            [("4950.00", "投放分析集群-第一批"), ("4880.00", "投放分析集群-第二批"), ("4920.00", "投放分析集群-第三批")],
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

    # 5. 2 组跨 2-3 天疑似拆单（工作日，单笔 2500-2800，窗口合计 >= 5000）
    cross_day_split_specs = [
        (
            "XSPLIT-1",
            "销售部",
            "云与软件服务",
            "飞书企业版",
            [
                ("2026-03-10", "2700.00", "销售团队协作席位增购-上期"),
                ("2026-03-12", "2600.00", "销售团队协作席位增购-下期"),
            ],
        ),
        (
            "XSPLIT-2",
            "运营部",
            "云与软件服务",
            "金山办公",
            [
                ("2026-02-10", "2800.00", "运营文档协同订阅-1"),
                ("2026-02-11", "2500.00", "运营文档协同订阅-2"),
            ],
        ),
    ]
    for group_id, dept, cat, vendor, items in cross_day_split_specs:
        total = sum(float(a) for _, a, _ in items)
        for idx, (exp_date, amt, note) in enumerate(items, start=1):
            records.append(
                {
                    "expense_date": exp_date,
                    "department": dept,
                    "category": cat,
                    "vendor": vendor,
                    "amount": amt,
                    "note": note,
                    "_mine_type": "cross_day_split",
                    "_mine_group": group_id,
                    "_mine_desc": f"跨日拆单第 {idx}/{len(items)} 笔（单笔 {amt} < 5000，窗口合计 {total:.2f} 元）",
                }
            )

    # 6. 3 笔周末 / 月末突击大额报销（>= 2000，精准落在高均价类别避免重复刷爆 IQR）
    timing_specs = [
        ("TIME-1", "2026-01-31", "市场部", "云与软件服务", "阿里云计算", "3400.00", "1月末周六集中云资源采购"),
        ("TIME-2", "2026-02-28", "行政部", "差旅住宿", "亚朵酒店", "2450.00", "2月末周六集中酒店结算"),
        ("TIME-3", "2026-03-30", "财务部", "云与软件服务", "飞书企业版", "3100.00", "3月末突击年度模块增购"),
    ]
    for group_id, exp_date, dept, cat, vendor, amt, note in timing_specs:
        records.append(
            {
                "expense_date": exp_date,
                "department": dept,
                "category": cat,
                "vendor": vendor,
                "amount": amt,
                "note": note,
                "_mine_type": "timing_anomaly",
                "_mine_group": group_id,
                "_mine_desc": f"周末/月末突击大额报销（{exp_date}，{amt} 元）",
            }
        )

    # 7. 2 笔摘要含敏感红旗词单据（安全工作日）
    keyword_specs = [
        ("KW-1", "2026-01-21", "销售部", "办公用品", "得力办公", "360.00", "无票补登-历史业务垫付"),
        ("KW-2", "2026-03-04", "财务部", "团队餐饮", "西贝莜面村", "920.00", "口头批准调账-临时招待"),
    ]
    for group_id, exp_date, dept, cat, vendor, amt, note in keyword_specs:
        records.append(
            {
                "expense_date": exp_date,
                "department": dept,
                "category": cat,
                "vendor": vendor,
                "amount": amt,
                "note": note,
                "_mine_type": "keyword_flag",
                "_mine_group": group_id,
                "_mine_desc": f"摘要命中敏感红旗词（{note}）",
            }
        )

    # 8. 3 笔低于 ¥500 的低额噪音（用于演示调高重要性门槛至 ¥500 后的精准降噪效果）
    low_noise_specs = [
        ("LOW-NOISE-1", "2026-02-16", "运营部", "市内交通", "高德打车", "380.00", "跨区多次打车（低额统计噪音）"),
        ("LOW-NOISE-2", "2026-01-17", "研发部", "市内交通", "滴滴出行", "125.00", "周六值班打车（低额非工作日噪音）"),
        ("LOW-NOISE-3", "2026-03-08", "行政部", "办公用品", "晨光文具", "210.00", "周日临时补买文具（低额非工作日噪音）"),
    ]
    for group_id, exp_date, dept, cat, vendor, amt, note in low_noise_specs:
        records.append(
            {
                "expense_date": exp_date,
                "department": dept,
                "category": cat,
                "vendor": vendor,
                "amount": amt,
                "note": note,
                "_mine_type": "low_materiality_noise",
                "_mine_group": group_id,
                "_mine_desc": f"低于 ¥500 重要性门槛的低额噪音（{amt} 元）",
            }
        )

    return records


def build_normal_records(
    rng: random.Random,
    count: int,
    existing_keys: set[tuple[str, str, str]],
) -> list[dict]:
    """生成稳态常规工作日流水，避开周末、月末大额与意外重复/跨日拆单。"""
    categories = list(CATEGORY_CONFIG.keys())
    # 记录 (department, vendor) 已有日期，避免常规数据碰巧 3 天内凑出 >= 5000 的假拆单
    dept_vendor_dates: dict[tuple[str, str], list[date]] = {}
    records: list[dict] = []

    while len(records) < count:
        cat = rng.choice(categories)
        low, high, vendors, notes = CATEGORY_CONFIG[cat]
        exp_date = rng.choice(_SAFE_WORKDAYS)
        dept = rng.choice(DEPARTMENTS)
        vendor = rng.choice(vendors)
        amount_val = round(rng.uniform(low, high), 2)
        amount_str = f"{amount_val:.2f}"
        note = rng.choice(notes)

        key = (exp_date, vendor, amount_str)
        if key in existing_keys:
            continue

        # 对于单笔较高的云与软件服务，避免同一部门同一供应商 7 天内撞单触发意外跨日拆单
        if amount_val >= 1500:
            parsed = date.fromisoformat(exp_date)
            prev_dates = dept_vendor_dates.get((dept, vendor), [])
            if any(abs((parsed - pd).days) < 7 for pd in prev_dates):
                continue
            dept_vendor_dates.setdefault((dept, vendor), []).append(parsed)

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
    all_records.sort(key=lambda r: r["expense_date"])

    assert len(all_records) == TOTAL_RECORDS, f"预期 {TOTAL_RECORDS} 条，实际 {len(all_records)} 条"

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)

    planted_report: dict[str, list[dict]] = {
        "duplicate": [],
        "dirty_amount": [],
        "high_spike": [],
        "split_invoice": [],
        "cross_day_split": [],
        "timing_anomaly": [],
        "keyword_flag": [],
        "low_materiality_noise": [],
    }

    with OUTPUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        for idx, rec in enumerate(all_records, start=1):
            voucher_id = f"V2026-{idx:04d}"
            csv_row_num = idx + 1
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

    print("=" * 72)
    print(f"已成功生成 {TOTAL_RECORDS} 条高信噪比模拟费用报销流水：{OUTPUT_CSV}")
    print("=" * 72)

    sections = [
        ("duplicate", "【地雷 1】5 组完全重复报销单据"),
        ("dirty_amount", "【地雷 2】3 条金额缺失或为负数脏数据"),
        ("high_spike", "【地雷 3】3 条明显大额异常尖峰"),
        ("split_invoice", "【地雷 4】2 组同日疑似拆单"),
        ("cross_day_split", "【地雷 5】2 组跨 2-3 天疑似拆单"),
        ("timing_anomaly", "【地雷 6】3 笔周末/月末突击大额报销"),
        ("keyword_flag", "【地雷 7】2 笔摘要敏感红旗词单据"),
        ("low_materiality_noise", "【地雷 8】3 笔低于 ¥500 低额噪音（降噪演示）"),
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
    print(f"总计：{TOTAL_RECORDS} 条（常规工作日流水 {normal_count} 条，埋雷 {len(anomaly_records)} 条）")
    print("=" * 72)


if __name__ == "__main__":
    main()
