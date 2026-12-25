"""带 Ground Truth 标签的离线审计与银企对账仿真数据集生成器（v3.1）。

特性：
- 仅使用 Python 标准库 + Decimal，固定随机种子（默认 seed=42），100% 可复现；
- 常规流水按对数正态分布（真实企业右偏金额特征）生成，规模 >= 1,000 笔；
- 同时内置标准舞弊正样本、困难正样本（实体变体重复与拆单）及困难负样本（正常右偏大额、
  小样本冷门类别、N 对 1 合并银行付款、跨行手续费尾差），用于量化 v2.0 及后续版本的真实精准度。
"""

from __future__ import annotations

import calendar
import math
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

CENT_QUANT = Decimal("0.01")
DEPARTMENTS = ["销售部", "研发部", "市场部", "运营部", "行政部", "财务部"]

# 6 大常规费用类别：(对数均值 mu, 对数标准差 sigma, 金额下限, 金额上限, 供应商列表, 常规备注)
NORMAL_CATEGORY_SPECS: dict[str, tuple[float, float, float, float, list[str], list[str]]] = {
    "办公用品": (
        5.2,
        0.48,
        55.0,
        460.0,
        ["得力办公", "晨光文具", "京东企业购", "齐心办公"],
        ["日常文具采购", "打印纸与耗材", "办公桌面用品", "会议白板笔采购"],
    ),
    "市内交通": (
        4.1,
        0.45,
        22.0,
        170.0,
        ["滴滴出行", "高德打车", "首汽约车", "地铁公交充值"],
        ["拜访客户打车费", "加班夜间打车", "外出办事交通费", "市区通勤报销"],
    ),
    "差旅住宿": (
        6.8,
        0.38,
        420.0,
        2100.0,
        ["携程商旅", "华住集团", "亚朵酒店", "如家商旅"],
        ["出差酒店住宿", "外地项目驻场住宿", "客户现场支持差旅", "季度巡检住宿费"],
    ),
    "团队餐饮": (
        6.2,
        0.45,
        180.0,
        1350.0,
        ["海底捞餐饮", "外婆家餐饮", "美团企业版", "西贝莜面村"],
        ["部门月度团建聚餐", "项目上线庆功餐", "客户商务工作餐", "加班工作晚餐"],
    ),
    "云与软件服务": (
        7.3,
        0.42,
        650.0,
        3600.0,
        ["阿里云计算", "腾讯云服务", "金山办公", "飞书企业版"],
        ["测试环境服务器月费", "企业邮箱续费", "办公软件订阅", "域名与证书续费"],
    ),
    "快递物流": (
        4.4,
        0.50,
        20.0,
        260.0,
        ["顺丰速运", "京东物流", "圆通速递", "德邦快递"],
        ["合同文件寄送", "样品快递费", "设备寄回运费", "发票邮寄费"],
    ),
}

# 2026 Q1 安全工作日（周一至周五，且避开每月最后 3 天以免误触发期末大额规则）
_SAFE_WORKDAYS: list[str] = []
for _offset in range(90):
    _d = date(2026, 1, 1) + timedelta(days=_offset)
    if _d.weekday() < 5:
        _last = calendar.monthrange(_d.year, _d.month)[1]
        if (_last - _d.day) >= 3:
            _SAFE_WORKDAYS.append(_d.isoformat())


def _dec(val: str | float | Decimal) -> Decimal:
    return Decimal(str(val)).quantize(CENT_QUANT, rounding=ROUND_HALF_UP)


def _cents(val: Decimal) -> int:
    return int(val * Decimal("100"))


def build_benchmark_dataset(seed: int = 42) -> dict[str, Any]:
    """构建带完整 Ground Truth 标签的 1,000+ 笔报销流水与配套银行流水评测集。"""
    rng = random.Random(seed)

    # 内部记录池：先构造全部专项样本，再补充常规对数正态流至 >= 1,000 笔
    raw_expenses: list[dict[str, Any]] = []
    # 用于防常规随机数据意外撞上专项指纹或 3 天内拆单
    occupied_exact_keys: set[tuple[str, str, Decimal]] = set()
    dept_vendor_dates: dict[tuple[str, str], list[date]] = {}

    def _add_exp(
        exp_date: str,
        dept: str,
        cat: str,
        vendor: str,
        amount: Decimal,
        note: str,
        label: str,
        group_id: str | None = None,
        bank_mode: str = "normal_ref",
        bank_meta: dict[str, Any] | None = None,
    ) -> None:
        occupied_exact_keys.add((exp_date, vendor, amount))
        raw_expenses.append(
            {
                "expense_date": exp_date,
                "department": dept,
                "category": cat,
                "vendor": vendor,
                "amount": amount,
                "note": note,
                "_label": label,
                "_group_id": group_id,
                "_bank_mode": bank_mode,
                "_bank_meta": bank_meta or {},
            }
        )

    # ==================================================================
    # 1. 标准舞弊正样本（基本盘）
    # ==================================================================
    # 1a) 6 组精准重复报销（每组 2 笔 = 12 笔；银行侧仅付第 1 笔 -> 第 2 笔同时为 true_book_only）
    exact_dup_specs = [
        ("EXDUP-1", "2026-01-12", "销售部", "差旅住宿", "携程商旅", "1280.00", "华东客户拜访住宿"),
        ("EXDUP-2", "2026-01-19", "市场部", "团队餐饮", "海底捞餐饮", "865.50", "渠道伙伴商务接待"),
        ("EXDUP-3", "2026-02-04", "研发部", "云与软件服务", "阿里云计算", "1560.00", "测试集群按月续费"),
        ("EXDUP-4", "2026-02-17", "行政部", "办公用品", "京东企业购", "398.00", "会议室耗材采购"),
        ("EXDUP-5", "2026-03-05", "运营部", "快递物流", "顺丰速运", "142.00", "活动物料加急寄送"),
        ("EXDUP-6", "2026-03-16", "财务部", "差旅住宿", "亚朵酒店", "960.00", "审计驻场住宿费"),
    ]
    for gid, dt, dept, cat, vendor, amt_s, note in exact_dup_specs:
        amt = _dec(amt_s)
        _add_exp(dt, dept, cat, vendor, amt, note, "exact_duplicate", gid, bank_mode="normal_ref")
        _add_exp(dt, dept, cat, vendor, amt, note, "exact_duplicate", gid, bank_mode="book_only_dup")

    # 1b) 4 组标准拆单（2 组同日 + 2 组跨 2-3 天，共 9 笔）
    std_split_specs = [
        (
            "STDSPLIT-1",
            "市场部",
            "云与软件服务",
            "阿里云计算",
            [("2026-01-14", "2650.00", "算力资源充值-A"), ("2026-01-14", "2580.00", "算力资源充值-B")],
        ),
        (
            "STDSPLIT-2",
            "研发部",
            "云与软件服务",
            "腾讯云服务",
            [("2026-02-09", "1850.00", "测试节点扩容-1"), ("2026-02-09", "1780.00", "测试节点扩容-2"), ("2026-02-09", "1690.00", "测试节点扩容-3")],
        ),
        (
            "STDSPLIT-3",
            "销售部",
            "云与软件服务",
            "飞书企业版",
            [("2026-03-10", "2700.00", "协作席位增购-上期"), ("2026-03-12", "2600.00", "协作席位增购-下期")],
        ),
        (
            "STDSPLIT-4",
            "运营部",
            "云与软件服务",
            "金山办公",
            [("2026-02-11", "2800.00", "文档协同订阅-1"), ("2026-02-12", "2450.00", "文档协同订阅-2")],
        ),
    ]
    for gid, dept, cat, vendor, legs in std_split_specs:
        for dt, amt_s, note in legs:
            _add_exp(dt, dept, cat, vendor, _dec(amt_s), note, "split_approval", gid, bank_mode="normal_ref")

    # 1c) 6 笔明显大额离群尖峰
    true_outlier_specs = [
        ("OUT-1", "2026-01-15", "行政部", "办公用品", "得力办公", "28600.00", "办公耗材批量采购"),
        ("OUT-2", "2026-01-22", "销售部", "市内交通", "首汽约车", "9850.00", "市区高频用车结算"),
        ("OUT-3", "2026-02-06", "市场部", "团队餐饮", "西贝莜面村", "36400.00", "大型客户答谢晚宴"),
        ("OUT-4", "2026-02-19", "运营部", "快递物流", "德邦快递", "12400.00", "异常整车物流结算"),
        ("OUT-5", "2026-03-09", "研发部", "差旅住宿", "华住集团", "29500.00", "外地集中培训住宿"),
        ("OUT-6", "2026-03-18", "财务部", "云与软件服务", "阿里云计算", "48500.00", "异常高额云算力采购"),
    ]
    for gid, dt, dept, cat, vendor, amt_s, note in true_outlier_specs:
        _add_exp(dt, dept, cat, vendor, _dec(amt_s), note, "true_outlier", gid, bank_mode="normal_ref")

    # 1d) 5 笔周末 / 月末大额突击报销
    timing_specs = [
        ("TIME-1", "2026-01-31", "市场部", "云与软件服务", "阿里云计算", "3400.00", "1月末周六集中云资源采购"),
        ("TIME-2", "2026-02-28", "行政部", "差旅住宿", "亚朵酒店", "2450.00", "2月末周六集中酒店结算"),
        ("TIME-3", "2026-03-30", "财务部", "云与软件服务", "飞书企业版", "3100.00", "3月末突击年度模块增购"),
        ("TIME-4", "2026-01-18", "销售部", "团队餐饮", "海底捞餐饮", "980.00", "周日客户接待聚餐"),
        ("TIME-5", "2026-02-15", "运营部", "差旅住宿", "携程商旅", "1350.00", "周日异地项目住宿"),
    ]
    for gid, dt, dept, cat, vendor, amt_s, note in timing_specs:
        _add_exp(dt, dept, cat, vendor, _dec(amt_s), note, "timing_anomaly", gid, bank_mode="normal_ref")

    # 1e) 5 笔摘要敏感词红旗单据
    keyword_specs = [
        ("KW-1", "2026-01-21", "销售部", "办公用品", "得力办公", "360.00", "无票补登-历史业务垫付"),
        ("KW-2", "2026-02-05", "财务部", "团队餐饮", "西贝莜面村", "920.00", "口头批准调账-临时招待"),
        ("KW-3", "2026-02-18", "市场部", "办公用品", "京东企业购", "410.00", "客户答谢礼品采购"),
        ("KW-4", "2026-03-04", "行政部", "快递物流", "顺丰速运", "185.00", "前期费用冲销重入"),
        ("KW-5", "2026-03-17", "研发部", "云与软件服务", "金山办公", "1480.00", "季度软件服务暂估入账"),
    ]
    for gid, dt, dept, cat, vendor, amt_s, note in keyword_specs:
        _add_exp(dt, dept, cat, vendor, _dec(amt_s), note, "keyword_red_flag", gid, bank_mode="normal_ref")

    # ==================================================================
    # 2. 困难正样本（专门暴露 v2.0 漏报盲区）
    # ==================================================================
    # 2a) 7 组【实体变体重复报销】（14 笔：供应商全简称/全角空格/分公司后缀差异，金额一致，同日或隔1天）
    fuzzy_dup_specs = [
        ("FZDUP-1", "2026-01-13", "2026-01-13", "销售部", "差旅住宿", "携程商旅", "携程旅行网（上海）有限公司", "1420.00"),
        ("FZDUP-2", "2026-01-20", "2026-01-21", "市场部", "团队餐饮", "海底捞餐饮", "海底捞　餐饮", "940.00"),
        ("FZDUP-3", "2026-02-03", "2026-02-03", "研发部", "云与软件服务", "阿里云计算", "阿里云计算有限公司北京分公司", "2180.00"),
        ("FZDUP-4", "2026-02-12", "2026-02-13", "行政部", "办公用品", "得力办公", "得力办公用品有限公司", "345.00"),
        ("FZDUP-5", "2026-02-24", "2026-02-24", "运营部", "快递物流", "顺丰速运", "顺丰速运（集团）有限公司", "198.00"),
        ("FZDUP-6", "2026-03-06", "2026-03-07", "销售部", "差旅住宿", "亚朵酒店", "上海亚朵酒店管理有限公司", "1160.00"),
        ("FZDUP-7", "2026-03-19", "2026-03-19", "财务部", "云与软件服务", "腾讯云服务", "腾讯云计算(北京)有限责任公司", "1890.00"),
    ]
    for gid, dt1, dt2, dept, cat, v1, v2, amt_s in fuzzy_dup_specs:
        amt = _dec(amt_s)
        _add_exp(dt1, dept, cat, v1, amt, "供应商业务费用结算", "fuzzy_vendor_duplicate", gid, bank_mode="normal_ref")
        _add_exp(dt2, dept, cat, v2, amt, "供应商业务费用结算（变体）", "fuzzy_vendor_duplicate", gid, bank_mode="normal_ref")

    # 2b) 4 组【实体变体跨日拆单】（8 笔：3 天内同部门向同一供应商不同变体拆单 >= 5000）
    fuzzy_split_specs = [
        (
            "FZSPLIT-1",
            "市场部",
            "云与软件服务",
            ("2026-01-16", "阿里云计算", "2680.00"),
            ("2026-01-19", "阿里云计算有限公司", "2520.00"),
        ),
        (
            "FZSPLIT-2",
            "研发部",
            "云与软件服务",
            ("2026-02-05", "腾讯云服务", "2750.00"),
            ("2026-02-06", "腾讯云计算有限责任公司", "2480.00"),
        ),
        (
            "FZSPLIT-3",
            "销售部",
            "差旅住宿",
            ("2026-02-23", "携程商旅", "2600.00"),
            ("2026-02-25", "携程旅行网（上海）有限公司", "2550.00"),
        ),
        (
            "FZSPLIT-4",
            "运营部",
            "云与软件服务",
            ("2026-03-11", "飞书企业版", "2590.00"),
            ("2026-03-12", "北京飞书科技有限公司", "2610.00"),
        ),
    ]
    for gid, dept, cat, (dt1, v1, a1), (dt2, v2, a2) in fuzzy_split_specs:
        _add_exp(dt1, dept, cat, v1, _dec(a1), "分期采购-首笔", "fuzzy_vendor_split", gid, bank_mode="normal_ref")
        _add_exp(dt2, dept, cat, v2, _dec(a2), "分期采购-尾笔", "fuzzy_vendor_split", gid, bank_mode="normal_ref")

    # ==================================================================
    # 3. 困难负样本（专门暴露 v2.0 误报陷阱）
    # ==================================================================
    # 3a) 9 笔【正常右偏大额单据】（合法高尾业务，检验普通 1.5*IQR 过度误报）
    skewed_normal_specs = [
        ("SKEW-1", "2026-01-08", "研发部", "云与软件服务", "阿里云计算", "6200.00", "年度生产集群基础续费（正常合同）"),
        ("SKEW-2", "2026-01-23", "市场部", "团队餐饮", "西贝莜面村", "2380.00", "季度全员团建正常聚餐"),
        ("SKEW-3", "2026-02-02", "行政部", "办公用品", "京东企业购", "920.00", "季度集中采购打印耗材"),
        ("SKEW-4", "2026-02-10", "销售部", "差旅住宿", "携程商旅", "3350.00", "华南大区五天联程出差住宿"),
        ("SKEW-5", "2026-02-20", "运营部", "快递物流", "顺丰速运", "560.00", "全国门店物料批量寄送"),
        ("SKEW-6", "2026-03-03", "研发部", "云与软件服务", "腾讯云服务", "5950.00", "季度安全证书与CDN正常结算"),
        ("SKEW-7", "2026-03-12", "市场部", "团队餐饮", "海底捞餐饮", "2250.00", "华东渠道大会工作晚宴"),
        ("SKEW-8", "2026-03-17", "行政部", "办公用品", "得力办公", "890.00", "新员工入职办公用品包采购"),
        ("SKEW-9", "2026-03-23", "销售部", "差旅住宿", "亚朵酒店", "3280.00", "年度行业展会连续四晚住宿"),
    ]
    for gid, dt, dept, cat, vendor, amt_s, note in skewed_normal_specs:
        _add_exp(dt, dept, cat, vendor, _dec(amt_s), note, "hard_neg_skewed_normal", gid, bank_mode="normal_ref")

    # 3b) 1 个【小样本冷门费用类别】（全表仅 5 笔合法单据，1 笔正常略高，检验 min_group_size=4 误报）
    small_sample_specs = [
        ("SMALL-1", "2026-01-15", "财务部", "法务专利咨询", "君合律师事务所", "820.00", "常规合同条款审阅"),
        ("SMALL-2", "2026-01-26", "财务部", "法务专利咨询", "君合律师事务所", "860.00", "商标续展基础咨询"),
        ("SMALL-3", "2026-02-10", "研发部", "法务专利咨询", "金杜律师事务所", "890.00", "软件著作权登记代理"),
        ("SMALL-4", "2026-03-02", "行政部", "法务专利咨询", "君合律师事务所", "910.00", "劳动合规标准咨询"),
        ("SMALL-5", "2026-03-18", "研发部", "法务专利咨询", "金杜律师事务所", "1680.00", "常规发明专利检索报告（正常略高）"),
    ]
    for gid, dt, dept, cat, vendor, amt_s, note in small_sample_specs:
        _add_exp(dt, dept, cat, vendor, _dec(amt_s), note, "hard_neg_small_sample", gid, bank_mode="normal_ref")

    # 3c) 10 组【N 对 1 合并银行付款】（24 笔合法报销 -> 银行侧合并为 10 笔转账）
    consolidated_specs = [
        ("CONS-1", "2026-01-09", "行政部", "办公用品", "得力办公", ["180.00", "210.00"]),
        ("CONS-2", "2026-01-14", "行政部", "办公用品", "晨光文具", ["125.00", "160.00", "195.00"]),
        ("CONS-3", "2026-01-21", "销售部", "市内交通", "滴滴出行", ["68.00", "82.00"]),
        ("CONS-4", "2026-02-03", "运营部", "快递物流", "顺丰速运", ["88.00", "112.00", "96.00"]),
        ("CONS-5", "2026-02-09", "市场部", "团队餐饮", "美团企业版", ["420.00", "510.00"]),
        ("CONS-6", "2026-02-18", "研发部", "差旅住宿", "华住集团", ["680.00", "720.00"]),
        ("CONS-7", "2026-02-24", "运营部", "快递物流", "京东物流", ["75.00", "95.00", "110.00"]),
        ("CONS-8", "2026-03-04", "行政部", "办公用品", "齐心办公", ["145.00", "175.00"]),
        ("CONS-9", "2026-03-11", "销售部", "差旅住宿", "如家商旅", ["590.00", "640.00", "610.00"]),
        ("CONS-10", "2026-03-19", "市场部", "团队餐饮", "外婆家餐饮", ["360.00", "430.00"]),
    ]
    for gid, dt, dept, cat, vendor, amts in consolidated_specs:
        for idx, amt_s in enumerate(amts, start=1):
            _add_exp(
                dt,
                dept,
                cat,
                vendor,
                _dec(amt_s),
                f"常规合并结算子单-{idx}",
                "hard_neg_consolidated_payment",
                gid,
                bank_mode="consolidated",
                bank_meta={"group_id": gid},
            )

    # 3d) 4 笔【小额跨行手续费尾差】（银行比账面多 2.00 元正常跨行手续费）
    bank_fee_specs = [
        ("FEE-1", "2026-01-16", "行政部", "办公用品", "齐心办公", "260.00"),
        ("FEE-2", "2026-02-06", "销售部", "差旅住宿", "华住集团", "980.00"),
        ("FEE-3", "2026-02-25", "运营部", "快递物流", "圆通速递", "130.00"),
        ("FEE-4", "2026-03-13", "市场部", "团队餐饮", "外婆家餐饮", "640.00"),
    ]
    for gid, dt, dept, cat, vendor, amt_s in bank_fee_specs:
        _add_exp(
            dt,
            dept,
            cat,
            vendor,
            _dec(amt_s),
            "常规跨行对公付款（含2元银行手续费）",
            "hard_neg_bank_fee",
            gid,
            bank_mode="bank_fee",
            bank_meta={"fee": Decimal("2.00")},
        )

    # ==================================================================
    # 4. 银企对账真实差异正样本（账面侧：额外有账无银 4 笔 + 真实金额不符 4 笔）
    # ==================================================================
    true_book_only_specs = [
        ("TBO-1", "2026-01-12", "行政部", "办公用品", "得力办公", "315.00"),
        ("TBO-2", "2026-02-04", "销售部", "差旅住宿", "亚朵酒店", "1120.00"),
        ("TBO-3", "2026-02-20", "运营部", "快递物流", "顺丰速运", "165.00"),
        ("TBO-4", "2026-03-16", "市场部", "团队餐饮", "海底捞餐饮", "780.00"),
    ]
    for gid, dt, dept, cat, vendor, amt_s in true_book_only_specs:
        _add_exp(dt, dept, cat, vendor, _dec(amt_s), "账面已记但未实际支付", "true_book_only", gid, bank_mode="book_only")

    true_mismatch_specs = [
        ("TMM-1", "2026-01-19", "行政部", "办公用品", "晨光文具", "280.00", Decimal("165.00")),
        ("TMM-2", "2026-02-11", "研发部", "云与软件服务", "金山办公", "1450.00", Decimal("-230.00")),
        ("TMM-3", "2026-03-03", "销售部", "差旅住宿", "携程商旅", "1320.00", Decimal("410.00")),
        ("TMM-4", "2026-03-20", "市场部", "团队餐饮", "西贝莜面村", "860.00", Decimal("-195.00")),
    ]
    for gid, dt, dept, cat, vendor, amt_s, delta in true_mismatch_specs:
        _add_exp(
            dt,
            dept,
            cat,
            vendor,
            _dec(amt_s),
            "实付金额与报销单存在大额差异",
            "true_amount_mismatch",
            gid,
            bank_mode="mismatch",
            bank_meta={"delta": delta},
        )

    # ==================================================================
    # 5. 常规合法基准流（对数正态分布，补足至总计 1,020 笔）
    # ==================================================================
    target_total = 1020
    normal_needed = target_total - len(raw_expenses)
    categories = list(NORMAL_CATEGORY_SPECS.keys())
    normal_added = 0

    while normal_added < normal_needed:
        cat = rng.choice(categories)
        mu, sigma, low, high, vendors, notes = NORMAL_CATEGORY_SPECS[cat]
        raw_val = math.exp(rng.gauss(mu, sigma))
        if raw_val < low or raw_val > high:
            continue
        amt = _dec(round(raw_val, 2))
        dt_str = rng.choice(_SAFE_WORKDAYS)
        dept = rng.choice(DEPARTMENTS)
        vendor = rng.choice(vendors)

        if (dt_str, vendor, amt) in occupied_exact_keys:
            continue

        # 避免常规高额云服务或差旅在 7 天内同部门同供应商碰巧触发意外跨日拆单
        if amt >= Decimal("1200.00"):
            parsed_d = date.fromisoformat(dt_str)
            prev_list = dept_vendor_dates.get((dept, vendor), [])
            if any(abs((parsed_d - pd).days) < 7 for pd in prev_list):
                continue
            dept_vendor_dates.setdefault((dept, vendor), []).append(parsed_d)

        bank_mode = "normal_ref" if rng.random() < 0.65 else "normal_delay"
        _add_exp(dt_str, dept, cat, vendor, amt, rng.choice(notes), "normal", None, bank_mode=bank_mode)
        normal_added += 1

    # 统一按日期排序并分配标准 voucher_id 与 row_number（模拟真实 CSV 顺序）
    rng.shuffle(raw_expenses)
    raw_expenses.sort(key=lambda r: (r["expense_date"], r["department"], r["vendor"]))

    expenses: list[dict[str, Any]] = []
    expense_labels: dict[str, dict[str, Any]] = {}
    consolidated_buckets: dict[str, list[dict[str, Any]]] = {}
    bank_raw: list[dict[str, Any]] = []

    for idx, rec in enumerate(raw_expenses, start=1):
        vid = f"BM2026-{idx:04d}"
        row_num = idx + 1
        amt: Decimal = rec["amount"]
        exp_obj = {
            "row_number": row_num,
            "voucher_id": vid,
            "expense_date": rec["expense_date"],
            "department": rec["department"],
            "category": rec["category"],
            "vendor": rec["vendor"],
            "amount": amt,
            "amount_cents": _cents(amt),
            "note": rec["note"],
        }
        expenses.append(exp_obj)

        label = rec["_label"]
        group_id = rec["_group_id"]
        bank_mode = rec["_bank_mode"]
        recon_label = "matched"
        if bank_mode in ("book_only", "book_only_dup"):
            recon_label = "true_book_only"
        elif bank_mode == "mismatch":
            recon_label = "true_amount_mismatch"
        elif bank_mode == "consolidated":
            recon_label = "hard_neg_consolidated_payment"
        elif bank_mode == "bank_fee":
            recon_label = "hard_neg_bank_fee"

        expense_labels[vid] = {
            "label": label,
            "group_id": group_id,
            "recon_label": recon_label,
            "category": rec["category"],
            "amount": amt,
        }

        # 生成对应银行流水
        exp_dt = date.fromisoformat(rec["expense_date"])
        if bank_mode == "normal_ref":
            tx_dt = (exp_dt + timedelta(days=rng.choice([0, 1]))).isoformat()
            bank_raw.append(
                {
                    "tx_date": tx_dt,
                    "counterparty": rec["vendor"],
                    "amount": amt,
                    "ref_voucher_id": vid,
                    "memo": f"对公转账-{rec['note']}",
                    "_recon_label": "matched",
                    "_group_id": group_id,
                }
            )
        elif bank_mode == "normal_delay":
            delay = rng.choice([1, 2])
            tx_dt = (exp_dt + timedelta(days=delay)).isoformat()
            bank_raw.append(
                {
                    "tx_date": tx_dt,
                    "counterparty": rec["vendor"],
                    "amount": amt,
                    "ref_voucher_id": "",
                    "memo": f"银联代付清算T+{delay}",
                    "_recon_label": "matched",
                    "_group_id": group_id,
                }
            )
        elif bank_mode == "consolidated":
            consolidated_buckets.setdefault(str(group_id), []).append(exp_obj)
        elif bank_mode == "bank_fee":
            fee: Decimal = rec["_bank_meta"]["fee"]
            bank_amt = (amt + fee).quantize(CENT_QUANT)
            tx_dt = (exp_dt + timedelta(days=1)).isoformat()
            bank_raw.append(
                {
                    "tx_date": tx_dt,
                    "counterparty": rec["vendor"],
                    "amount": bank_amt,
                    "ref_voucher_id": vid,
                    "memo": f"跨行付款（含手续费{fee:.2f}元）",
                    "_recon_label": "hard_neg_bank_fee",
                    "_group_id": group_id,
                }
            )
        elif bank_mode == "mismatch":
            delta: Decimal = rec["_bank_meta"]["delta"]
            bank_amt = (amt + delta).quantize(CENT_QUANT)
            tx_dt = (exp_dt + timedelta(days=1)).isoformat()
            bank_raw.append(
                {
                    "tx_date": tx_dt,
                    "counterparty": rec["vendor"],
                    "amount": bank_amt,
                    "ref_voucher_id": vid,
                    "memo": "对公汇款（实付金额不符）",
                    "_recon_label": "true_amount_mismatch",
                    "_group_id": group_id,
                }
            )
        # bank_mode in ("book_only", "book_only_dup") 不生成银行流水

    # 为 10 组 N 对 1 合并付款各生成 1 笔汇总银行流水
    for gid, members in sorted(consolidated_buckets.items()):
        total_amt = sum((m["amount"] for m in members), start=Decimal("0.00")).quantize(CENT_QUANT)
        latest_dt = max(date.fromisoformat(m["expense_date"]) for m in members)
        tx_dt = (latest_dt + timedelta(days=1)).isoformat()
        bank_raw.append(
            {
                "tx_date": tx_dt,
                "counterparty": members[0]["vendor"],
                "amount": total_amt,
                "ref_voucher_id": "",
                "memo": f"合并付款（含{len(members)}笔报销单）",
                "_recon_label": "hard_neg_consolidated_payment",
                "_group_id": gid,
            }
        )

    # 额外 5 笔真实有银无账（true_bank_only）
    true_bank_only_specs = [
        ("TBO-BANK-1", "2026-01-25", "某私人会所餐饮", "4680.00", "夜间POS刷卡（无凭证）"),
        ("TBO-BANK-2", "2026-02-08", "未知个人账户-李某", "3200.00", "疑似账外私户转款"),
        ("TBO-BANK-3", "2026-02-22", "某奢侈品商行", "6500.00", "未见报销审批单据"),
        ("TBO-BANK-4", "2026-03-08", "未知个人账户-赵某", "2850.00", "疑似账外资金流出"),
        ("TBO-BANK-5", "2026-03-22", "境外未登记服务商", "5120.00", "无对应账面记录"),
    ]
    for gid, dt, party, amt_s, memo in true_bank_only_specs:
        bank_raw.append(
            {
                "tx_date": dt,
                "counterparty": party,
                "amount": _dec(amt_s),
                "ref_voucher_id": "",
                "memo": memo,
                "_recon_label": "true_bank_only",
                "_group_id": gid,
            }
        )

    bank_raw.sort(key=lambda r: (r["tx_date"], r["counterparty"], r["amount"]))
    bank_txs: list[dict[str, Any]] = []
    bank_labels: dict[str, dict[str, Any]] = {}

    for idx, rec in enumerate(bank_raw, start=1):
        btx_id = f"BMBNK-{idx:04d}"
        amt = rec["amount"]
        bank_txs.append(
            {
                "row_number": idx + 1,
                "bank_tx_id": btx_id,
                "tx_date": rec["tx_date"],
                "counterparty": rec["counterparty"],
                "amount": amt,
                "amount_cents": _cents(amt),
                "ref_voucher_id": rec["ref_voucher_id"],
                "memo": rec["memo"],
            }
        )
        bank_labels[btx_id] = {
            "recon_label": rec["_recon_label"],
            "group_id": rec["_group_id"],
            "amount": amt,
        }

    return {
        "seed": seed,
        "expenses": expenses,
        "bank_txs": bank_txs,
        "ground_truth": {
            "expenses": expense_labels,
            "bank_txs": bank_labels,
        },
    }
