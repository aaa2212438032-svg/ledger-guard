"""LLM 外发三层脱敏器（v4.3）：纯标准库实现，防商业机密与原始摘要外泄。

三层防护机制：
1. 第一层（实体代号映射）：真实往来单位 -> 往来单位_01，真实部门 -> 部门_01，人员 -> 人员_01；
2. 第二层（阻断自由文本摘要外发）：默认 strip_raw_notes=True，移除全部原始 note / memo / 自由备注，
   并清理 summary 中夹带的原始摘要文本；
3. 第三层（无损防撞车还原）：按占位符长度降序还原，确保如 往来单位_10 永远先于 往来单位_1 还原。
"""

from __future__ import annotations

import copy
import re
from typing import Any

_VENDOR_KEYS = frozenset({"vendor", "counterparty", "canonical_vendor", "vendor_name"})
_VENDOR_LIST_KEYS = frozenset({"vendors_involved"})
_DEPT_KEYS = frozenset({"department"})
_PERSON_KEYS = frozenset({"employee", "applicant", "approver", "reviewer", "handler", "person"})
_RAW_NOTE_KEYS = frozenset({"note", "memo", "raw_note", "review_comment", "remark"})

_PLACEHOLDER_PATTERN = re.compile(r"(?:往来单位|部门|人员)_\d+")


class AuditSanitizer:
    """面向内部审计外发数据的确定性三层脱敏与还原器。"""

    def __init__(self, strip_raw_notes: bool = True) -> None:
        self.strip_raw_notes = strip_raw_notes
        self._vendor_to_token: dict[str, str] = {}
        self._dept_to_token: dict[str, str] = {}
        self._person_to_token: dict[str, str] = {}
        self._token_to_real: dict[str, str] = {}
        self._raw_notes_seen: list[str] = []

    @property
    def sanitized_entities_count(self) -> int:
        return len(self._token_to_real)

    @property
    def entity_mapping(self) -> dict[str, str]:
        """返回 {占位符: 真实实体名} 的只读副本。"""
        return dict(self._token_to_real)

    def _register(self, raw_value: Any, kind: str) -> str:
        text = str(raw_value or "").strip()
        if not text:
            return text
        if kind == "vendor":
            store, prefix = self._vendor_to_token, "往来单位"
        elif kind == "dept":
            store, prefix = self._dept_to_token, "部门"
        else:
            store, prefix = self._person_to_token, "人员"

        if text not in store:
            idx = len(store) + 1
            token = f"{prefix}_{idx:02d}"
            store[text] = token
            self._token_to_real[token] = text
        return store[text]

    def register_custom_mapping(self, token: str, real_value: str) -> None:
        """显式注册占位符与真实名称映射（便于单测覆盖任意编号边界）。"""
        self._token_to_real[str(token)] = str(real_value)

    def _collect_entities_and_notes(self, obj: Any) -> None:
        """先全量扫描收集全部实体名和原始摘要，确保 summary 等复合文本可被完整脱敏。"""
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in _VENDOR_KEYS and isinstance(v, str) and v.strip():
                    self._register(v, "vendor")
                elif k in _VENDOR_LIST_KEYS and isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and item.strip():
                            self._register(item, "vendor")
                elif k in _DEPT_KEYS and isinstance(v, str) and v.strip():
                    self._register(v, "dept")
                elif k in _PERSON_KEYS and isinstance(v, str) and v.strip():
                    self._register(v, "person")
                elif k in _RAW_NOTE_KEYS and isinstance(v, str) and v.strip():
                    self._raw_notes_seen.append(v.strip())
                else:
                    self._collect_entities_and_notes(v)
        elif isinstance(obj, list):
            for item in obj:
                self._collect_entities_and_notes(item)

    def _mask_string(self, text: str) -> str:
        result = text
        # 先清除原始自由文本摘要片段（长度降序，避免短词误删）
        if self.strip_raw_notes and self._raw_notes_seen:
            for raw_note in sorted(set(self._raw_notes_seen), key=len, reverse=True):
                if raw_note and raw_note in result:
                    result = result.replace(f"（{raw_note}）", "")
                    result = result.replace(f"({raw_note})", "")
                    result = result.replace(raw_note, "[摘要已脱敏]")
        # 再按真实实体名长度降序替换为代号，避免长公司名被简称部分替换
        all_real_to_token: list[tuple[str, str]] = [
            *self._vendor_to_token.items(),
            *self._dept_to_token.items(),
            *self._person_to_token.items(),
        ]
        all_real_to_token.sort(key=lambda pair: (-len(pair[0]), pair[0]))
        for real_name, token in all_real_to_token:
            if real_name and real_name in result:
                result = result.replace(real_name, token)
        return result

    def _transform(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            cleaned: dict[str, Any] = {}
            for k, v in obj.items():
                if self.strip_raw_notes and k in _RAW_NOTE_KEYS:
                    # 第二层：严格剔除原始自由文本摘要字段
                    continue
                if k in _VENDOR_KEYS and isinstance(v, str):
                    cleaned[k] = self._register(v, "vendor")
                elif k in _VENDOR_LIST_KEYS and isinstance(v, list):
                    cleaned[k] = [
                        self._register(item, "vendor") if isinstance(item, str) else item
                        for item in v
                    ]
                elif k in _DEPT_KEYS and isinstance(v, str):
                    cleaned[k] = self._register(v, "dept")
                elif k in _PERSON_KEYS and isinstance(v, str):
                    cleaned[k] = self._register(v, "person")
                elif k == "summary" and isinstance(v, str):
                    cleaned[k] = self._mask_string(v)
                else:
                    cleaned[k] = self._transform(v)
            return cleaned
        if isinstance(obj, list):
            return [self._transform(item) for item in obj]
        if isinstance(obj, str):
            return self._mask_string(obj)
        return obj

    def sanitize_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """深拷贝并对整个外发审计载荷执行第一、二层脱敏。"""
        cloned = copy.deepcopy(payload)
        self._collect_entities_and_notes(cloned)
        return self._transform(cloned)

    def restore_text(self, text: str) -> str:
        """第三层：按占位符长度降序无损还原真实名称，严防前缀撞车。"""
        if not text or not self._token_to_real:
            return text
        result = str(text)
        ordered_tokens = sorted(
            self._token_to_real.items(),
            key=lambda pair: (-len(pair[0]), pair[0]),
        )
        for token, real_name in ordered_tokens:
            if token in result:
                result = result.replace(token, real_name)
        return result

    def restore_structure(self, obj: Any) -> Any:
        """递归还原任意嵌套字典/列表中的脱敏占位符。"""
        if isinstance(obj, dict):
            return {k: self.restore_structure(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.restore_structure(item) for item in obj]
        if isinstance(obj, str):
            return self.restore_text(obj)
        return obj

    def find_unresolved_tokens(self, text: str) -> list[str]:
        """完整性校验：检查还原后的文本中是否仍残留未还原占位符。"""
        if not text:
            return []
        known = set(self._token_to_real.keys())
        return [tok for tok in _PLACEHOLDER_PATTERN.findall(text) if tok in known]
