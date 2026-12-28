"""生成 10,000 行真实企业业务报销账务与配套银行对账单（用于全链路压力测试）。

固定随机种子（seed=2026），100% 可复现；全链路 Decimal 精确生成金额。
输出：
- data/stress_expenses_10k.csv（10,000 行费用明细）
- data/stress_bank_10k.csv（配套银行流水，含正常支付、T+1/T+2 延迟、N 对 1 合并付款、手续费尾差、金额不符、有账无银、有银无账）
"""

from __future__ import annotations

import csv
import math
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_EXPENSES = ROOT / "data" / "stress_expenses_10k.csv"
OUT_BANK = ROOT / "data" / "stress_bank_10k.csv"

DEPARTMENTS = ["研发部", "市场部", "销售部", "行政部", "财务部", "采购部", "人力部", "运维部"]

CATEGORY_SPECS: dict[str, tuple[float, float, list[str]]] = {
    "差旅住宿": (6.4, 0.42, ["携程商旅", "华住酒店管理有限公司", "如家商旅", "东航商旅", "锦江酒店"]),
    "云服务费": (7.3, 0.45, ["阿里云计算有限公司", "腾讯云科技", "华为云计算", "金山云网络"]),
    "办公用品": (5.6, 0.45, ["得力办公用品有限公司", "晨光文具", "齐心办公", "京东企业购"]),
    "团队餐饮": (6.2, 0.38, ["西贝莜面村", "海底捞餐饮", "外婆家餐饮", "绿洲餐饮管理", "眉州东坡"]),
    "市场推广": (7.5, 0.48, ["字节巨量引擎", "分众传媒广告", "蓝色光标营销", "星河会展服务"]),
    "咨询服务": (7.6, 0.45, ["德勤管理咨询", "安永商务咨询", "麦肯锡企业顾问", "瑞华财税咨询"]),
    "物流快递": (5.2, 0.42, ["顺丰速运有限公司", "京东物流", "跨越速运", "中通快运"]),
    "会议培训": (6.7, 0.40, ["极客时间培训", "得到企业大学", "中欧商学院培训", "万豪会议中心"]),
}

NORMAL_NOTES = [
    "常规月度业务结算",
    "项目阶段服务费用",
    "季度采购审批单已附发票",
    "部门日常运营保障支出",
    "客户现场交付差旅费",
    "年度框架协议分期结算",
    "例行办公耗材采购",
    "技术支持与运维保障费",
]


def _dec(val: float) -> Decimal:
    return Decimal(str(round(val, 2))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _workdays_in_2026() -> list[date]:
    days: list[date] = []
    cur = date(2026, 1, 5)
    end = date(2026, 12, 24)
    while cur <= end:
        if cur.weekday() < 5 and cur.day <= 26:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def generate_10k_stress_dataset(seed: int = 2026) -> dict[str, int]:
    rng = random.Random(seed)
    workdays = _workdays_in_2026()
    categories = list(CATEGORY_SPECS.keys())

    expense_rows: list[dict[str, str]] = []
    vid_seq = 1

    def next_vid(prefix: str = "V2026") -> str:
        nonlocal vid_seq
        v = f"{prefix}-{vid_seq:05d}"
        vid_seq += 1
        return v

    # 1. 埋入精准地雷（共 ~165 行，覆盖全部规则）
    # 1a. 15 条数据完整性剔除行
    for i in range(15):
        expense_rows.append(
            {
                "voucher_id": next_vid(),
                "expense_date": rng.choice(workdays).isoformat(),
                "department": rng.choice(DEPARTMENTS),
                "category": "办公用品",
                "vendor": "得力办公用品有限公司",
                "amount": "" if i % 2 == 0 else "N/A",
                "note": "格式缺失待补正样本",
            }
        )

    # 1b. 12 组重复报销（含 6 组精确 + 6 组实体变体隔日重复）
    dup_pairs = [
        ("携程商旅", "携程旅行网（上海）有限公司"),
        ("阿里云计算有限公司", "阿里云计算"),
        ("得力办公用品有限公司", "得力办公"),
        ("顺丰速运有限公司", "顺丰速运"),
        ("西贝莜面村", "西贝莜面村餐饮管理"),
        ("华住酒店管理有限公司", "华住酒店"),
    ]
    for i in range(12):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[i % len(DEPARTMENTS)]
        amt = _dec(rng.uniform(800, 2600))
        if i < 6:
            v1 = v2 = dup_pairs[i][0]
            dt2 = dt
        else:
            v1, v2 = dup_pairs[i - 6]
            dt2 = dt + timedelta(days=1)
        for v_name, d_use in ((v1, dt), (v2, dt2)):
            expense_rows.append(
                {
                    "voucher_id": next_vid(),
                    "expense_date": d_use.isoformat(),
                    "department": dept,
                    "category": "差旅住宿",
                    "vendor": v_name,
                    "amount": f"{amt:.2f}",
                    "note": "重复提报测试样本",
                }
            )

    # 1c. 10 组跨日拆单（3 日窗口内单笔 2200~2800，合计 >= 5000）
    for i in range(10):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[(i + 2) % len(DEPARTMENTS)]
        v_pair = dup_pairs[i % len(dup_pairs)]
        for k, amt_val in enumerate((Decimal("2650.00"), Decimal("2580.00"))):
            expense_rows.append(
                {
                    "voucher_id": next_vid(),
                    "expense_date": (dt + timedelta(days=k)).isoformat(),
                    "department": dept,
                    "category": "办公用品",
                    "vendor": v_pair[k % 2],
                    "amount": f"{amt_val:.2f}",
                    "note": f"跨日拆分采购第{k + 1}批",
                }
            )

    # 1d. 8 组卡线规避审批（每组 3 笔落入 [4500, 5000)）
    for i in range(8):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[(i + 1) % len(DEPARTMENTS)]
        vendor = f"星耀商业服务{i + 1}部"
        for k, amt_val in enumerate((Decimal("4850.00"), Decimal("4920.00"), Decimal("4980.00"))):
            expense_rows.append(
                {
                    "voucher_id": next_vid(),
                    "expense_date": (dt + timedelta(days=k * 10)).isoformat(),
                    "department": dept,
                    "category": "咨询服务",
                    "vendor": vendor,
                    "amount": f"{amt_val:.2f}",
                    "note": f"阶段顾问费卡线样本{k + 1}",
                }
            )

    # 1e. 10 条极端大额异常波动
    for i in range(10):
        cat = categories[i % len(categories)]
        mu, _, vendors = CATEGORY_SPECS[cat]
        spike = _dec(math.exp(mu) * 18.0 + rng.uniform(5000, 15000))
        expense_rows.append(
            {
                "voucher_id": next_vid(),
                "expense_date": rng.choice(workdays).isoformat(),
                "department": DEPARTMENTS[i % len(DEPARTMENTS)],
                "category": cat,
                "vendor": vendors[0],
                "amount": f"{spike:.2f}",
                "note": "专项采购大额异常测试",
            }
        )

    # 1f. 12 笔周末/月末大额时间异常
    weekends = [date(2026, 3, 7), date(2026, 4, 18), date(2026, 5, 16), date(2026, 7, 11), date(2026, 9, 19), date(2026, 11, 14)]
    month_ends = [date(2026, 1, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 8, 31), date(2026, 10, 31), date(2026, 12, 31)]
    for i in range(12):
        dt = weekends[i] if i < 6 else month_ends[i - 6]
        expense_rows.append(
            {
                "voucher_id": next_vid(),
                "expense_date": dt.isoformat(),
                "department": DEPARTMENTS[i % len(DEPARTMENTS)],
                "category": "团队餐饮",
                "vendor": "绿洲餐饮管理",
                "amount": f"{_dec(rng.uniform(2400, 3800)):.2f}",
                "note": "非工作日或期末集中招待",
            }
        )

    # 1g. 10 笔摘要异常关键词（含 2 条防公式注入测试）
    kw_notes = [
        "=SUM(1,1)无票暂估招待费",
        "+HYPERLINK(1)口头批准补登",
        "年度客户礼品采买",
        "无票先入账后补发票",
        "临时调账挂账处理",
        "跨期暂估咨询费",
        "口头批准紧急支出",
        "商务礼品采购无清单",
        "手工调账冲抵差额",
        "无票报销待财务确认",
    ]
    for i, note in enumerate(kw_notes):
        expense_rows.append(
            {
                "voucher_id": next_vid(),
                "expense_date": rng.choice(workdays).isoformat(),
                "department": DEPARTMENTS[i % len(DEPARTMENTS)],
                "category": "办公用品",
                "vendor": "齐心办公",
                "amount": f"{_dec(rng.uniform(600, 1400)):.2f}",
                "note": note,
            }
        )

    # 1h. 15 组红字冲销配对（正单 + 负单 = 30 行）
    for i in range(15):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[i % len(DEPARTMENTS)]
        amt = _dec(rng.uniform(500, 1800))
        expense_rows.append(
            {
                "voucher_id": next_vid(),
                "expense_date": dt.isoformat(),
                "department": dept,
                "category": "物流快递",
                "vendor": "京东物流",
                "amount": f"{amt:.2f}",
                "note": "错录原单",
            }
        )
        expense_rows.append(
            {
                "voucher_id": next_vid(),
                "expense_date": (dt + timedelta(days=1)).isoformat(),
                "department": dept,
                "category": "物流快递",
                "vendor": "京东物流",
                "amount": f"-{amt:.2f}",
                "note": "红字冲销原错录单据",
            }
        )

    # 2. 用真实稳态右偏常规流水补足至精确 10,000 行
    remaining = 10_000 - len(expense_rows)
    for _ in range(remaining):
        cat = rng.choice(categories)
        mu, sigma, vendors = CATEGORY_SPECS[cat]
        # 控制正常流水不要频繁落入 4500~5000 卡线区或极端尖峰区，模拟真实高信噪比账本
        val = math.exp(rng.gauss(mu, sigma * 0.72))
        val = max(35.0, min(val, 4200.0))
        amt = _dec(val)
        expense_rows.append(
            {
                "voucher_id": next_vid(),
                "expense_date": rng.choice(workdays).isoformat(),
                "department": rng.choice(DEPARTMENTS),
                "category": cat,
                "vendor": rng.choice(vendors),
                "amount": f"{amt:.2f}",
                "note": rng.choice(NORMAL_NOTES),
            }
        )

    rng.shuffle(expense_rows)

    OUT_EXPENSES.parent.mkdir(parents=True, exist_ok=True)
    with OUT_EXPENSES.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"],
        )
        writer.writeheader()
        writer.writerows(expense_rows)

    # 3. 生成配套银行流水（针对所有正数合法费用行）
    valid_positives = []
    for r in expense_rows:
        try:
            d = Decimal(r["amount"])
            if d > 0:
                valid_positives.append(r)
        except Exception:
            continue

    bank_rows: list[dict[str, str]] = []
    b_seq = 1

    def next_btx() -> str:
        nonlocal b_seq
        tx = f"BNK2026-{b_seq:05d}"
        b_seq += 1
        return tx

    used_indices: set[int] = set()

    # 3a. 30 组 N 对 1 合并付款（找同供应商、3 天内 2 笔未用的）
    by_vendor_idx: dict[str, list[int]] = {}
    for idx, r in enumerate(valid_positives):
        by_vendor_idx.setdefault(r["vendor"], []).append(idx)

    consolidated_created = 0
    for vendor, idxs in by_vendor_idx.items():
        if consolidated_created >= 30:
            break
        idxs_sorted = sorted(idxs, key=lambda i: valid_positives[i]["expense_date"])
        i = 0
        while i + 1 < len(idxs_sorted) and consolidated_created < 30:
            a, b = idxs_sorted[i], idxs_sorted[i + 1]
            if a in used_indices or b in used_indices:
                i += 1
                continue
            d1 = date.fromisoformat(valid_positives[a]["expense_date"])
            d2 = date.fromisoformat(valid_positives[b]["expense_date"])
            if abs((d2 - d1).days) <= 2:
                used_indices.add(a)
                used_indices.add(b)
                tot = Decimal(valid_positives[a]["amount"]) + Decimal(valid_positives[b]["amount"])
                bank_rows.append(
                    {
                        "bank_tx_id": next_btx(),
                        "tx_date": (max(d1, d2) + timedelta(days=1)).isoformat(),
                        "counterparty": vendor,
                        "amount": f"{tot:.2f}",
                        "ref_voucher_id": "",
                        "memo": "合并批量付款",
                    }
                )
                consolidated_created += 1
                i += 2
            else:
                i += 1

    # 3b. 其余正数费用：留 15 笔有账无银、10 笔金额不符、15 笔手续费尾差，其余正常核销
    book_only_left = 15
    mismatch_left = 10
    fee_left = 15

    for idx, r in enumerate(valid_positives):
        if idx in used_indices:
            continue
        amt = Decimal(r["amount"])
        dt = date.fromisoformat(r["expense_date"])

        if book_only_left > 0 and idx % 500 == 17:
            book_only_left -= 1
            continue

        if mismatch_left > 0 and idx % 700 == 31 and amt > Decimal("300"):
            mismatch_left -= 1
            bank_rows.append(
                {
                    "bank_tx_id": next_btx(),
                    "tx_date": dt.isoformat(),
                    "counterparty": r["vendor"],
                    "amount": f"{(amt + Decimal('150.00')):.2f}",
                    "ref_voucher_id": r["voucher_id"],
                    "memo": "实付金额与账面差异",
                }
            )
            continue

        if fee_left > 0 and idx % 400 == 53:
            fee_left -= 1
            bank_rows.append(
                {
                    "bank_tx_id": next_btx(),
                    "tx_date": (dt + timedelta(days=1)).isoformat(),
                    "counterparty": r["vendor"],
                    "amount": f"{(amt + Decimal('2.00')):.2f}",
                    "ref_voucher_id": r["voucher_id"],
                    "memo": "含跨行转账手续费",
                }
            )
            continue

        # 75% 带凭证号精确匹配，25% 留空且 T+1 延迟模拟网银实务
        has_ref = (idx % 4 != 0)
        bank_rows.append(
            {
                "bank_tx_id": next_btx(),
                "tx_date": (dt if has_ref else dt + timedelta(days=1)).isoformat(),
                "counterparty": r["vendor"],
                "amount": f"{amt:.2f}",
                "ref_voucher_id": r["voucher_id"] if has_ref else "",
                "memo": "网银对公转账",
            }
        )

    # 3c. 15 笔有银无账（疑似账外资金流出）
    for i in range(15):
        bank_rows.append(
            {
                "bank_tx_id": next_btx(),
                "tx_date": rng.choice(workdays).isoformat(),
                "counterparty": f"未知外部账户_{i + 1}",
                "amount": f"{_dec(rng.uniform(1200, 6800)):.2f}",
                "ref_voucher_id": "",
                "memo": "未见对应账面凭证划款",
            }
        )

    with OUT_BANK.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["bank_tx_id", "tx_date", "counterparty", "amount", "ref_voucher_id", "memo"],
        )
        writer.writeheader()
        writer.writerows(bank_rows)

    return {
        "expense_rows": len(expense_rows),
        "bank_rows": len(bank_rows),
        "consolidated_groups": consolidated_created,
    }


if __name__ == "__main__":
    stats = generate_10k_stress_dataset()
    print(f"Generated 10k stress dataset: {stats}")
    print(f"  Expenses: {OUT_EXPENSES} ({OUT_EXPENSES.stat().st_size / 1024:.1f} KB)")
    print(f"  Bank:     {OUT_BANK} ({OUT_BANK.stat().st_size / 1024:.1f} KB)")
