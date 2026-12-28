"""生成“地狱级混乱格式” 10,000 行企业账务与银行对账单（极限压力测试）。

输出 3 份真实企业常见烂格式文件：
1. data/chaos_expenses_10k.xlsx
   - 多 Sheet（无用封面页 + 真实明细页 + 汇总页）
   - 前 4 行装饰性合并抬头 + 单位说明（真正表头在第 5 行）
   - 奇葩中文列名 + 借方发生额 / 贷方发生额 分列
   - 纵向合并单元格（部门/日期块）
   - 中途穿插 小计 / 本月合计 / 合计 / 制表人 页脚行
   - 混杂金额格式（¥1,280.50、会计括号负数 (1,280.00)、全角空格）与多种日期格式
   - 毒摘要（=SUM(1,1)、+HYPERLINK(1)、-2+3、@CMD）与 25 条脏/缺损行
2. data/chaos_bank_10k.tsv（GB18030 编码 + 制表符分隔 + 中文网银抬头）
3. data/chaos_expenses_html_disguised.xls（OA 导出的 HTML <table> 伪装 .xls）
"""

from __future__ import annotations

import csv
import math
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

ROOT = Path(__file__).resolve().parent.parent
OUT_XLSX = ROOT / "data" / "chaos_expenses_10k.xlsx"
OUT_BANK_TSV = ROOT / "data" / "chaos_bank_10k.tsv"
OUT_HTML_XLS = ROOT / "data" / "chaos_expenses_html_disguised.xls"

DEPARTMENTS = ["研发部", "市场部", "销售部", "行政部", "财务部", "采购部", "人力部", "运维部"]
CATEGORY_SPECS: dict[str, tuple[float, float, list[str]]] = {
    "差旅住宿": (6.4, 0.40, ["携程商旅", "携程旅行网（上海）有限公司", "华住酒店管理有限公司", "东航商旅"]),
    "云服务费": (7.2, 0.42, ["阿里云计算有限公司", "阿里云计算", "腾讯云科技", "华为云计算"]),
    "办公用品": (5.5, 0.42, ["得力办公用品有限公司", "得力办公", "晨光文具", "齐心办公"]),
    "团队餐饮": (6.1, 0.36, ["西贝莜面村", "海底捞餐饮", "外婆家餐饮", "绿洲餐饮管理"]),
    "市场推广": (7.4, 0.44, ["字节巨量引擎", "分众传媒广告", "蓝色光标营销", "星河会展服务"]),
    "咨询服务": (7.5, 0.42, ["德勤管理咨询", "安永商务咨询", "瑞华财税咨询"]),
    "物流快递": (5.2, 0.40, ["顺丰速运有限公司", "顺丰速运", "京东物流", "跨越速运"]),
}

NORMAL_NOTES = [
    "常规月度结算",
    "项目阶段服务费用（已附电子发票）",
    "部门运营保障支出",
    "季度框架协议分期款",
    "客户交付现场差旅",
    "日常办公耗材补充",
]


def _dec(val: float) -> Decimal:
    return Decimal(str(round(val, 2))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _fmt_messy_date(d: date, rng: random.Random) -> str:
    mode = rng.randint(0, 3)
    if mode == 0:
        return d.isoformat()
    if mode == 1:
        return d.strftime("%Y/%m/%d")
    if mode == 2:
        return d.strftime("%Y.%m.%d")
    return f"{d.year}年{d.month}月{d.day}日"


def _fmt_messy_amount(amt: Decimal, rng: random.Random, is_credit: bool = False) -> str:
    abs_amt = abs(amt)
    mode = rng.randint(0, 3)
    if is_credit:
        if mode == 0:
            return f"({abs_amt:,.2f})"  # 会计括号负数
        return f"¥{abs_amt:,.2f}"
    if mode == 0:
        return f"¥{abs_amt:,.2f}"
    if mode == 1:
        return f"￥ {abs_amt:,.2f} "
    if mode == 2:
        return f"{abs_amt:,.2f}"
    return f"{abs_amt:.2f}"


def generate_chaos_dataset(seed: int = 9999) -> dict[str, int | str]:
    rng = random.Random(seed)
    workdays = [
        date(2026, 1, 5) + timedelta(days=i)
        for i in range(350)
        if (date(2026, 1, 5) + timedelta(days=i)).weekday() < 5
        and (date(2026, 1, 5) + timedelta(days=i)).day <= 26
    ]
    categories = list(CATEGORY_SPECS.keys())

    detail_rows: list[dict[str, str | Decimal | date | bool]] = []
    vid_seq = 1

    def next_vid() -> str:
        nonlocal vid_seq
        v = f"记-2026-{vid_seq:05d}"
        vid_seq += 1
        return v

    # 1. 埋入 25 条问题/缺损行
    for i in range(25):
        detail_rows.append(
            {
                "voucher_id": next_vid(),
                "iso_date": rng.choice(workdays),
                "date_str": "2026-13-45" if i % 5 == 0 else rng.choice(workdays).isoformat(),
                "dept": "" if i % 6 == 0 else rng.choice(DEPARTMENTS),
                "category": "办公用品",
                "vendor": "" if i % 7 == 0 else "得力办公用品有限公司",
                "debit_str": "待核对" if i % 2 == 0 else "",
                "credit_str": "",
                "note": "缺损脏行样本",
                "amount": Decimal("0"),
                "is_dirty": True,
                "is_rev": False,
            }
        )

    # 2. 10 组实体变体重复 + 8 组跨日拆单 + 6 组卡线 + 8 条大额波动 + 8 条毒摘要
    dup_pairs = [
        ("携程商旅", "携程旅行网（上海）有限公司"),
        ("阿里云计算有限公司", "阿里云计算"),
        ("得力办公用品有限公司", "得力办公"),
        ("顺丰速运有限公司", "顺丰速运"),
    ]
    for i in range(10):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[i % len(DEPARTMENTS)]
        amt = _dec(rng.uniform(900, 2400))
        v1, v2 = dup_pairs[i % len(dup_pairs)]
        for v_use, d_use in ((v1, dt), (v2, dt + timedelta(days=1))):
            detail_rows.append(
                {
                    "voucher_id": next_vid(),
                    "iso_date": d_use,
                    "date_str": _fmt_messy_date(d_use, rng),
                    "dept": dept,
                    "category": "差旅住宿",
                    "vendor": v_use,
                    "debit_str": _fmt_messy_amount(amt, rng),
                    "credit_str": "",
                    "note": "实体变体隔日重复",
                    "amount": amt,
                    "is_dirty": False,
                    "is_rev": False,
                }
            )

    for i in range(8):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[(i + 1) % len(DEPARTMENTS)]
        v1, v2 = dup_pairs[i % len(dup_pairs)]
        for k, amt in enumerate((Decimal("2650.00"), Decimal("2550.00"))):
            d_use = dt + timedelta(days=k)
            detail_rows.append(
                {
                    "voucher_id": next_vid(),
                    "iso_date": d_use,
                    "date_str": _fmt_messy_date(d_use, rng),
                    "dept": dept,
                    "category": "办公用品",
                    "vendor": v1 if k == 0 else v2,
                    "debit_str": _fmt_messy_amount(amt, rng),
                    "credit_str": "",
                    "note": f"跨日拆分采购{k + 1}",
                    "amount": amt,
                    "is_dirty": False,
                    "is_rev": False,
                }
            )

    for i in range(6):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[(i + 3) % len(DEPARTMENTS)]
        vendor = f"极光咨询服务{i + 1}部"
        for k, amt in enumerate((Decimal("4810.00"), Decimal("4920.00"), Decimal("4975.00"))):
            d_use = dt + timedelta(days=k * 7)
            detail_rows.append(
                {
                    "voucher_id": next_vid(),
                    "iso_date": d_use,
                    "date_str": _fmt_messy_date(d_use, rng),
                    "dept": dept,
                    "category": "咨询服务",
                    "vendor": vendor,
                    "debit_str": _fmt_messy_amount(amt, rng),
                    "credit_str": "",
                    "note": "卡线审批测试",
                    "amount": amt,
                    "is_dirty": False,
                    "is_rev": False,
                }
            )

    for i in range(8):
        cat = categories[i % len(categories)]
        mu, _, vendors = CATEGORY_SPECS[cat]
        amt = _dec(math.exp(mu) * 16.0 + rng.uniform(8000, 18000))
        d_use = rng.choice(workdays)
        detail_rows.append(
            {
                "voucher_id": next_vid(),
                "iso_date": d_use,
                "date_str": _fmt_messy_date(d_use, rng),
                "dept": DEPARTMENTS[i % len(DEPARTMENTS)],
                "category": cat,
                "vendor": vendors[0],
                "debit_str": _fmt_messy_amount(amt, rng),
                "credit_str": "",
                "note": "极端大额采购测试",
                "amount": amt,
                "is_dirty": False,
                "is_rev": False,
            }
        )

    poison_notes = [
        "=SUM(1,1)无票暂估招待费",
        "+HYPERLINK(1)口头批准补登",
        "-2+3临时调账说明",
        "@CMD|' /C calc'!A0礼品",
        "无票报销待补票",
        "口头批准紧急支付",
        "临时调账挂账处理",
        "商务礼品采购清单缺",
    ]
    for i, note in enumerate(poison_notes):
        d_use = rng.choice(workdays)
        amt = _dec(rng.uniform(700, 1400))
        detail_rows.append(
            {
                "voucher_id": next_vid(),
                "iso_date": d_use,
                "date_str": _fmt_messy_date(d_use, rng),
                "dept": DEPARTMENTS[i % len(DEPARTMENTS)],
                "category": "办公用品",
                "vendor": "齐心办公",
                "debit_str": _fmt_messy_amount(amt, rng),
                "credit_str": "",
                "note": note,
                "amount": amt,
                "is_dirty": False,
                "is_rev": False,
            }
        )

    # 3. 12 组红字冲销（使用贷方分列与会计括号负数混用）
    for i in range(12):
        dt = rng.choice(workdays)
        dept = DEPARTMENTS[i % len(DEPARTMENTS)]
        amt = _dec(rng.uniform(600, 1800))
        detail_rows.append(
            {
                "voucher_id": next_vid(),
                "iso_date": dt,
                "date_str": _fmt_messy_date(dt, rng),
                "dept": dept,
                "category": "物流快递",
                "vendor": "京东物流",
                "debit_str": _fmt_messy_amount(amt, rng),
                "credit_str": "",
                "note": "原错录单据",
                "amount": amt,
                "is_dirty": False,
                "is_rev": False,
            }
        )
        d_rev = dt + timedelta(days=1)
        use_paren_debit = (i % 2 == 0)
        detail_rows.append(
            {
                "voucher_id": next_vid(),
                "iso_date": d_rev,
                "date_str": _fmt_messy_date(d_rev, rng),
                "dept": dept,
                "category": "物流快递",
                "vendor": "京东物流",
                "debit_str": f"({amt:,.2f})" if use_paren_debit else "",
                "credit_str": "" if use_paren_debit else _fmt_messy_amount(amt, rng),
                "note": "红字冲销原错录",
                "amount": -amt,
                "is_dirty": False,
                "is_rev": True,
            }
        )

    # 4. 常规流水补足至精确 10,000 行
    remaining = 10_000 - len(detail_rows)
    for _ in range(remaining):
        cat = rng.choice(categories)
        mu, sigma, vendors = CATEGORY_SPECS[cat]
        val = max(30.0, min(math.exp(rng.gauss(mu, sigma * 0.72)), 4200.0))
        amt = _dec(val)
        d_use = rng.choice(workdays)
        detail_rows.append(
            {
                "voucher_id": next_vid(),
                "iso_date": d_use,
                "date_str": _fmt_messy_date(d_use, rng),
                "dept": rng.choice(DEPARTMENTS),
                "category": cat,
                "vendor": rng.choice(vendors),
                "debit_str": _fmt_messy_amount(amt, rng),
                "credit_str": "",
                "note": rng.choice(NORMAL_NOTES),
                "amount": amt,
                "is_dirty": False,
                "is_rev": False,
            }
        )

    rng.shuffle(detail_rows)

    # 5. 构建多 Sheet 混乱 Excel（封面 + 真实台账 + 装饰汇总页）
    wb = Workbook()
    ws_cover = wb.active
    ws_cover.title = "封面说明"
    ws_cover.append(["XX 集团财务部 2026 年度报销导出说明"])
    ws_cover.append(["导出系统：用友/OA 历史归档"])
    ws_cover.append(["本页仅为说明，正式数据见“费用明细台账_2026”页签。"])

    ws = wb.create_sheet("费用明细台账_2026")
    # 前 4 行装饰性合并抬头
    ws.merge_cells("A1:H1")
    ws["A1"] = "XX集团有限公司 2026年度费用报销明细汇总表（内部资料）"
    ws["A1"].font = Font(size=14, bold=True)
    ws["A1"].alignment = Alignment(horizontal="center")
    ws.merge_cells("A2:H2")
    ws["A2"] = "导出范围：2026-01-01 至 2026-12-31   币种：人民币   单位：元"
    ws.append([])  # 第 3 行空行
    ws.merge_cells("A4:H4")
    ws["A4"] = "说明：含借贷分列、会计括号负数及纵向合并部门单元格"

    # 第 5 行：真正表头（故意采用奇葩中文别名 + 借贷分列）
    ws.append(["凭证字号", "业务日期", "成本中心", "科目名称", "收款方全称", "借方发生额", "贷方发生额", "报销事由"])

    valid_total = Decimal("0.00")
    cur_excel_row = 6
    inserted_subtotals = 0
    for idx, r in enumerate(detail_rows):
        if not r["is_dirty"]:
            valid_total += r["amount"]  # type: ignore[operator]
        ws.append(
            [
                r["voucher_id"],
                r["date_str"],
                r["dept"],
                r["category"],
                r["vendor"],
                r["debit_str"],
                r["credit_str"],
                r["note"],
            ]
        )
        cur_excel_row += 1
        # 每 2500 行插一条中途“小计”汇总行干扰解析
        if (idx + 1) in (2500, 5000, 7500):
            ws.append(["小计", "", "", "", "", "", "", f"第{idx + 1}行阶段小计"])
            cur_excel_row += 1
            inserted_subtotals += 1

    # 底部合计行 + 签字页脚（验证表内合计核对与页脚剥离）
    ws.append(["合计", "", "", "", "", f"{valid_total:,.2f}", "", f"共 {len(detail_rows)} 笔"])
    ws.append(["制表人：张三", "", "审核人：李四", "", "日期：2026-12-28", "", "", ""])

    # 在前 40 行制造几处真实的纵向合并单元格（部门列）
    ws.merge_cells("C6:C8")
    ws.merge_cells("C10:C12")

    ws_sum = wb.create_sheet("打印汇总")
    ws_sum.append(["说明", "金额"])
    ws_sum.append(["本年总计", f"{valid_total:,.2f}"])

    OUT_XLSX.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT_XLSX)

    # 6. 生成 GB18030 编码、制表符分隔的银行对账单 .tsv
    positives = [r for r in detail_rows if (not r["is_dirty"]) and (not r["is_rev"]) and r["amount"] > 0]  # type: ignore[operator]
    bank_rows: list[dict[str, str]] = []
    b_seq = 1
    used: set[int] = set()

    # 20 组 N 对 1 合并付款
    by_vendor: dict[str, list[int]] = {}
    for idx, r in enumerate(positives):
        by_vendor.setdefault(str(r["vendor"]), []).append(idx)

    merged_cnt = 0
    for vendor, idxs in by_vendor.items():
        if merged_cnt >= 20:
            break
        idxs_sorted = sorted(idxs, key=lambda i: positives[i]["iso_date"])  # type: ignore[index,return-value]
        i = 0
        while i + 1 < len(idxs_sorted) and merged_cnt < 20:
            a, b = idxs_sorted[i], idxs_sorted[i + 1]
            if a in used or b in used:
                i += 1
                continue
            d1: date = positives[a]["iso_date"]  # type: ignore[assignment]
            d2: date = positives[b]["iso_date"]  # type: ignore[assignment]
            if abs((d2 - d1).days) <= 2:
                used.add(a)
                used.add(b)
                tot = positives[a]["amount"] + positives[b]["amount"]  # type: ignore[operator]
                bank_rows.append(
                    {
                        "回单号": f"HK{b_seq:06d}",
                        "付款日期": (max(d1, d2) + timedelta(days=1)).isoformat(),
                        "对方户名": vendor,
                        "实付金额": f"¥{tot:,.2f}",
                        "附言凭证号": "",
                        "附言": "网银批量汇总付款",
                    }
                )
                b_seq += 1
                merged_cnt += 1
                i += 2
            else:
                i += 1

    book_only_left = 12
    mismatch_left = 8
    fee_left = 12
    for idx, r in enumerate(positives):
        if idx in used:
            continue
        amt: Decimal = r["amount"]  # type: ignore[assignment]
        dt: date = r["iso_date"]  # type: ignore[assignment]
        if book_only_left > 0 and idx % 600 == 13:
            book_only_left -= 1
            continue
        if mismatch_left > 0 and idx % 800 == 29 and amt > Decimal("300"):
            mismatch_left -= 1
            bank_rows.append(
                {
                    "回单号": f"HK{b_seq:06d}",
                    "付款日期": dt.strftime("%Y/%m/%d"),
                    "对方户名": str(r["vendor"]),
                    "实付金额": f"¥{(amt + Decimal('88.00')):,.2f}",
                    "附言凭证号": str(r["voucher_id"]),
                    "附言": "金额不符差异样本",
                }
            )
            b_seq += 1
            continue
        if fee_left > 0 and idx % 500 == 41:
            fee_left -= 1
            bank_rows.append(
                {
                    "回单号": f"HK{b_seq:06d}",
                    "付款日期": (dt + timedelta(days=1)).isoformat(),
                    "对方户名": str(r["vendor"]),
                    "实付金额": f"{(amt + Decimal('2.50')):,.2f}",
                    "附言凭证号": str(r["voucher_id"]),
                    "附言": "含跨行手续费",
                }
            )
            b_seq += 1
            continue
        has_ref = (idx % 3 != 0)
        bank_rows.append(
            {
                "回单号": f"HK{b_seq:06d}",
                "付款日期": (dt if has_ref else dt + timedelta(days=1)).strftime("%Y-%m-%d" if has_ref else "%Y/%m/%d"),
                "对方户名": str(r["vendor"]),
                "实付金额": f"{amt:,.2f}",
                "附言凭证号": str(r["voucher_id"]) if has_ref else "",
                "附言": "对公转账",
            }
        )
        b_seq += 1

    # 10 笔有银无账
    for i in range(10):
        bank_rows.append(
            {
                "回单号": f"HK{b_seq:06d}",
                "付款日期": rng.choice(workdays).isoformat(),
                "对方户名": f"账外不明收款方{i + 1}",
                "实付金额": f"{_dec(rng.uniform(1000, 5000)):,.2f}",
                "附言凭证号": "",
                "附言": "未见对应报销凭证",
            }
        )
        b_seq += 1

    with OUT_BANK_TSV.open("w", encoding="gb18030", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["回单号", "付款日期", "对方户名", "实付金额", "附言凭证号", "附言"],
            delimiter="\t",
        )
        writer.writeheader()
        writer.writerows(bank_rows)

    # 7. 生成伪装成 .xls 的 HTML <table>（OA 常见导出）
    html_lines = [
        "<html><head><meta charset='utf-8'></head><body><table>",
        "<tr><th colspan='7'>OA导出费用明细表（HTML伪装XLS）</th></tr>",
        "<tr><th>凭证号</th><th>日期</th><th>部门</th><th>科目</th><th>往来单位</th><th>金额</th><th>摘要</th></tr>",
    ]
    for r in positives[:200]:
        html_lines.append(
            f"<tr><td>{r['voucher_id']}</td><td>{r['date_str']}</td><td>{r['dept']}</td>"
            f"<td>{r['category']}</td><td>{r['vendor']}</td><td>{r['debit_str']}</td><td>{r['note']}</td></tr>"
        )
    html_lines.append("<tr><td>合计</td><td></td><td></td><td></td><td></td><td>0</td><td>页脚汇总</td></tr>")
    html_lines.append("</table></body></html>")
    OUT_HTML_XLS.write_text("\n".join(html_lines), encoding="utf-8")

    return {
        "xlsx_detail_rows": len(detail_rows),
        "subtotals_injected": inserted_subtotals,
        "valid_total": f"{valid_total:.2f}",
        "bank_tsv_rows": len(bank_rows),
        "consolidated_groups": merged_cnt,
        "html_xls_rows": 200,
    }


if __name__ == "__main__":
    stats = generate_chaos_dataset()
    print(f"Generated CHAOS stress dataset: {stats}")
    print(f"  XLSX:     {OUT_XLSX} ({OUT_XLSX.stat().st_size / 1024:.1f} KB)")
    print(f"  BANK TSV: {OUT_BANK_TSV} ({OUT_BANK_TSV.stat().st_size / 1024:.1f} KB)")
    print(f"  HTML XLS: {OUT_HTML_XLS} ({OUT_HTML_XLS.stat().st_size / 1024:.1f} KB)")
