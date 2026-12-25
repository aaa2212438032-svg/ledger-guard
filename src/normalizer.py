"""通用中文企业供应商实体归一化、相似度判定与并查集聚类模块（v3.2）。

设计原则：
- 仅使用 Python 标准库（difflib、re、unicodedata），零外部依赖；
- 严禁硬编码任何具体公司名称，完全基于通用中文企业命名规律（行政区划、括号地域、
  法务主体后缀与通用行业尾缀）及字符串相似度算法实现。
"""

from __future__ import annotations

import difflib
import re
import unicodedata

# 通用中国省级/重点城市/大区行政前缀（仅当剥离后核心字号 >= 2 字时生效）
_REGION_PREFIXES: tuple[str, ...] = (
    "中国",
    "中华",
    "华东",
    "华南",
    "华北",
    "华中",
    "西南",
    "西北",
    "东北",
    "北京",
    "上海",
    "天津",
    "重庆",
    "深圳",
    "广州",
    "杭州",
    "成都",
    "苏州",
    "南京",
    "武汉",
    "西安",
    "广东",
    "浙江",
    "江苏",
    "山东",
    "四川",
    "福建",
    "湖北",
    "湖南",
)

# 通用分支机构正则（如“北京分公司”、“上海分部”、“华东营业部”）
_BRANCH_SUFFIX_RE = re.compile(
    r"(?:北京|上海|天津|重庆|深圳|广州|杭州|成都|苏州|南京|武汉|西安|华东|华南|华北|华中|西南|西北|东北)?"
    r"(?:分公司|子公司|办事处|营业部|分部|支行|分行)$"
)

# 按长度降序排列的通用法务与行业后缀（剥离时严格保证核心字号至少保留 2 个字符）
_GENERIC_SUFFIXES: tuple[str, ...] = tuple(
    sorted(
        {
            "有限责任公司",
            "股份有限公司",
            "集团股份有限公司",
            "集团有限公司",
            "管理有限公司",
            "科技有限公司",
            "信息技术有限公司",
            "网络科技有限公司",
            "电子商务有限公司",
            "有限公司",
            "股份公司",
            "集团公司",
            "总公司",
            "管理公司",
            "科技公司",
            "信息技术",
            "网络科技",
            "电子商务",
            "酒店管理",
            "餐饮管理",
            "企业管理",
            "办公用品",
            "云计算",
            "旅行网",
            "企业版",
            "旗舰版",
            "专业版",
            "商旅",
            "科技",
            "网络",
            "软件",
            "计算",
            "服务",
            "餐饮",
            "酒店",
            "用品",
            "办公",
            "速运",
            "物流",
            "快递",
            "集团",
            "公司",
            "管理",
            "企业",
            "商务",
            "咨询",
            "代理",
            "中心",
            "控股",
            "实业",
            "贸易",
            "云",
        },
        key=len,
        reverse=True,
    )
)

_PAREN_RE = re.compile(r"\([^)]*\)")
_PUNCT_SPACE_RE = re.compile(r"[\s\-_·.,/\\&'\"`~!?@#$%^*+=|<>:;，。、；：！？【】《》“”‘’]+")


def normalize_vendor_name(raw_name: str) -> str:
    """将原始供应商名称归一化为核心字号（保留至少 2 个有效字符，防剥空）。"""
    if not raw_name:
        return ""

    # 1. Unicode NFKC 标准化（全角空格/括号/字母数字统一转为半角）
    text = unicodedata.normalize("NFKC", str(raw_name)).strip().lower()
    if not text:
        return ""

    # 2. 剥离括号内的地域/集团/分支说明（如 (上海)、(北京)、(集团)）
    no_paren = _PAREN_RE.sub("", text)
    text = no_paren if len(no_paren.strip()) >= 2 else text

    # 3. 去除空白与常见标点符号
    text = _PUNCT_SPACE_RE.sub("", text)
    if len(text) <= 2:
        return text

    # 4. 剥离尾部地域分公司后缀
    candidate = _BRANCH_SUFFIX_RE.sub("", text)
    if len(candidate) >= 2:
        text = candidate

    # 5. 迭代剥离通用法务/行业尾缀（按长度降序，始终保护核心字号 >= 2 字）
    changed = True
    while changed and len(text) > 2:
        changed = False
        for suffix in _GENERIC_SUFFIXES:
            if text.endswith(suffix) and len(text) - len(suffix) >= 2:
                text = text[: -len(suffix)]
                changed = True
                break

    # 6. 剥离前导通用地域前缀（如“上海XX” -> “XX”，仅当剩余长度 >= 2）
    for prefix in _REGION_PREFIXES:
        if text.startswith(prefix) and len(text) - len(prefix) >= 2:
            text = text[len(prefix) :]
            break

    # 7. 若剥离地域前缀后又露出尾部通用词，再做一次保护性收尾
    changed = True
    while changed and len(text) > 2:
        changed = False
        for suffix in _GENERIC_SUFFIXES:
            if text.endswith(suffix) and len(text) - len(suffix) >= 2:
                text = text[: -len(suffix)]
                changed = True
                break

    return text


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _shared_prefix_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def are_vendors_similar(name_a: str, name_b: str, threshold: float = 0.65) -> bool:
    """判定两个供应商名称是否指向同一商业实体。"""
    norm_a = normalize_vendor_name(name_a)
    norm_b = normalize_vendor_name(name_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True

    shorter, longer = (norm_a, norm_b) if len(norm_a) <= len(norm_b) else (norm_b, norm_a)
    if len(shorter) >= 2 and (longer.startswith(shorter) or shorter in longer):
        return True

    if _shared_prefix_len(norm_a, norm_b) >= 2:
        bg_a = _bigrams(norm_a)
        bg_b = _bigrams(norm_b)
        union = bg_a | bg_b
        jaccard = (len(bg_a & bg_b) / len(union)) if union else 0.0
        seq_ratio = difflib.SequenceMatcher(None, norm_a, norm_b).ratio()
        if max(jaccard, seq_ratio) >= threshold:
            return True

    return False


def cluster_similar_vendors(names: list[str], threshold: float = 0.65) -> dict[str, str]:
    """使用并查集（Union-Find）将互为变体的供应商稳定聚类到同一个规范键（canonical key）。"""
    unique_raw = sorted({str(n) for n in names if n is not None})
    if not unique_raw:
        return {}

    # 先按归一化核心字号精确归并，大幅缩减后续两两比较规模
    norm_to_raws: dict[str, list[str]] = {}
    for raw in unique_raw:
        norm = normalize_vendor_name(raw) or raw.strip()
        norm_to_raws.setdefault(norm, []).append(raw)

    unique_norms = sorted(norm_to_raws.keys())
    parent = {k: k for k in unique_norms}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: str, y: str) -> None:
        rx, ry = find(x), find(y)
        if rx == ry:
            return
        # 稳定选择更短（同长度按字典序更小）的核心字号作为代表元
        if (len(rx), rx) <= (len(ry), ry):
            parent[ry] = rx
        else:
            parent[rx] = ry

    n = len(unique_norms)
    for i in range(n):
        for j in range(i + 1, n):
            if are_vendors_similar(unique_norms[i], unique_norms[j], threshold=threshold):
                union(unique_norms[i], unique_norms[j])

    result: dict[str, str] = {}
    for norm, raws in norm_to_raws.items():
        canonical = find(norm)
        for raw in raws:
            result[raw] = canonical
    return result
