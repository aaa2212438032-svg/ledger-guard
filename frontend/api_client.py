"""纯 HTTP 通信层（v0.5）：通过 httpx 调用 FastAPI 后端，零依赖 src/。"""

from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_API_URL = "http://127.0.0.1:8000"
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _guess_upload_mime(filename: str) -> str:
    return _XLSX_MIME if filename.lower().endswith(".xlsx") else "text/csv"


class APIClientError(Exception):
    """后端 API 调用统一异常（携带友好中文消息与 HTTP 状态码）。"""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class LedgerGuardAPIClient:
    """LedgerGuard REST API 客户端，支持注入自定义 BaseTransport 供离线测试。"""

    def __init__(
        self,
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        raw_url = base_url if base_url is not None else os.getenv("LEDGER_GUARD_API_URL", DEFAULT_API_URL)
        self.base_url = raw_url.rstrip("/")
        self._transport = transport

    def _request(
        self,
        method: str,
        path: str,
        timeout: float = 15.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(transport=self._transport, timeout=timeout) as client:
                response = client.request(method, url, **kwargs)
        except httpx.ConnectError as exc:
            raise APIClientError(
                f"无法连接后端服务（{self.base_url}）。请先在终端启动：uvicorn src.api:app --reload",
                status_code=None,
            ) from exc
        except httpx.TimeoutException as exc:
            raise APIClientError(
                f"请求后端接口超时（{path}，超时 {timeout:.0f}s），请稍后重试。",
                status_code=None,
            ) from exc
        except httpx.HTTPError as exc:
            raise APIClientError(f"网络通信异常：{exc}", status_code=None) from exc

        if not response.is_success:
            detail = self._extract_error_detail(response)
            raise APIClientError(detail, status_code=response.status_code)

        try:
            data = response.json()
        except ValueError as exc:
            raise APIClientError(
                f"后端返回了无法解析的非 JSON 响应（HTTP {response.status_code}）。",
                status_code=response.status_code,
            ) from exc

        if not isinstance(data, dict):
            raise APIClientError("后端响应格式不符合预期（需要 JSON 对象）。", status_code=response.status_code)
        return data

    @staticmethod
    def _extract_error_detail(response: httpx.Response) -> str:
        try:
            payload = response.json()
            if isinstance(payload, dict) and payload.get("detail"):
                return str(payload["detail"])
        except ValueError:
            pass
        return f"请求失败（HTTP {response.status_code}）"

    def check_health(self) -> dict[str, Any]:
        """检查后端服务健康状态（超时 3 秒）。"""
        return self._request("GET", "/health", timeout=3.0)

    def upload_audit_csv(
        self,
        filename: str,
        file_bytes: bytes,
        split_window_days: int | None = None,
        materiality_threshold: str | int | float | None = None,
        enable_timing_rules: bool | None = None,
        enable_keyword_rules: bool | None = None,
        enable_fuzzy_vendor: bool | None = None,
        duplicate_date_tolerance: int | None = None,
        outlier_method: str | None = None,
        min_group_size: int | None = None,
        allow_reversals: bool | None = None,
        split_threshold: str | int | float | None = None,
        exempt_travel_weekend: bool | None = None,
    ) -> dict[str, Any]:
        """上传报销流水 CSV/Excel 并触发清洗、审计与入库（可选透传 v2.1/v3.2/v3.8 规则参数）。"""
        params: dict[str, Any] = {}
        if split_window_days is not None:
            params["split_window_days"] = int(split_window_days)
        if materiality_threshold is not None:
            params["materiality_threshold"] = str(materiality_threshold)
        if enable_timing_rules is not None:
            params["enable_timing_rules"] = bool(enable_timing_rules)
        if enable_keyword_rules is not None:
            params["enable_keyword_rules"] = bool(enable_keyword_rules)
        if enable_fuzzy_vendor is not None:
            params["enable_fuzzy_vendor"] = bool(enable_fuzzy_vendor)
        if duplicate_date_tolerance is not None:
            params["duplicate_date_tolerance"] = int(duplicate_date_tolerance)
        if outlier_method is not None:
            params["outlier_method"] = str(outlier_method)
        if min_group_size is not None:
            params["min_group_size"] = int(min_group_size)
        if allow_reversals is not None:
            params["allow_reversals"] = bool(allow_reversals)
        if split_threshold is not None:
            params["split_threshold"] = str(split_threshold)
        if exempt_travel_weekend is not None:
            params["exempt_travel_weekend"] = bool(exempt_travel_weekend)

        request_kwargs: dict[str, Any] = {
            "files": {"file": (filename, file_bytes, _guess_upload_mime(filename))},
        }
        if params:
            request_kwargs["params"] = params

        return self._request(
            "POST",
            "/api/v1/audit/upload",
            timeout=30.0,
            **request_kwargs,
        )

    def get_batch_summary(self, batch_id: int) -> dict[str, Any]:
        """查询指定批次的各部门费用汇总。"""
        return self._request("GET", f"/api/v1/batches/{int(batch_id)}/summary", timeout=10.0)

    def get_batch_alerts(self, batch_id: int) -> dict[str, Any]:
        """查询指定批次的全部审计告警。"""
        return self._request("GET", f"/api/v1/batches/{int(batch_id)}/alerts", timeout=10.0)

    def get_batch_expenses(self, batch_id: int) -> dict[str, Any]:
        """查询指定批次全部合法入库的原始流水明细。"""
        return self._request("GET", f"/api/v1/batches/{int(batch_id)}/expenses", timeout=10.0)

    def generate_batch_report(self, batch_id: int) -> dict[str, Any]:
        """调用大模型生成中文 Markdown 内部审计报告（超时 45 秒）。"""
        return self._request("POST", f"/api/v1/batches/{int(batch_id)}/report", timeout=45.0)

    def upload_bank_reconciliation(
        self,
        batch_id: int,
        filename: str,
        file_bytes: bytes,
        date_tolerance_days: int = 3,
        enable_consolidated_matching: bool | None = None,
        fee_tolerance_yuan: str | float | None = None,
        max_bundle_size: int | None = None,
        enable_fuzzy_counterparty: bool | None = None,
    ) -> dict[str, Any]:
        """上传银行对账单 CSV 并执行指定批次的银企对账（可选透传 v3.3 合并付款与手续费容差参数）。"""
        params: dict[str, Any] = {"date_tolerance_days": int(date_tolerance_days)}
        if enable_consolidated_matching is not None:
            params["enable_consolidated_matching"] = bool(enable_consolidated_matching)
        if fee_tolerance_yuan is not None:
            params["fee_tolerance_yuan"] = str(fee_tolerance_yuan)
        if max_bundle_size is not None:
            params["max_bundle_size"] = int(max_bundle_size)
        if enable_fuzzy_counterparty is not None:
            params["enable_fuzzy_counterparty"] = bool(enable_fuzzy_counterparty)
        return self._request(
            "POST",
            f"/api/v1/batches/{int(batch_id)}/reconcile",
            timeout=30.0,
            files={"file": (filename, file_bytes, _guess_upload_mime(filename))},
            params=params,
        )

    def get_batch_reconciliation(self, batch_id: int) -> dict[str, Any]:
        """查询指定批次已落库的银企对账汇总与明细。"""
        return self._request(
            "GET",
            f"/api/v1/batches/{int(batch_id)}/reconciliation",
            timeout=10.0,
        )

    def update_alert_review(
        self,
        alert_id: int,
        review_status: str,
        reviewer: str,
        review_comment: str,
    ) -> dict[str, Any]:
        """提交单条告警的人工复核处置结果。"""
        return self._request(
            "PATCH",
            f"/api/v1/alerts/{int(alert_id)}/review",
            timeout=10.0,
            json={
                "review_status": review_status,
                "reviewer": reviewer,
                "review_comment": review_comment,
            },
        )

    def download_batch_workpaper(self, batch_id: int) -> bytes:
        """从后端下载指定批次的多页签 Excel 审计底稿二进制字节流（.xlsx）。"""
        path = f"/api/v1/batches/{int(batch_id)}/workpaper"
        url = f"{self.base_url}{path}"
        timeout = 30.0
        try:
            with httpx.Client(transport=self._transport, timeout=timeout) as client:
                response = client.request("GET", url)
        except httpx.ConnectError as exc:
            raise APIClientError(
                f"无法连接后端服务（{self.base_url}）。请先在终端启动：uvicorn src.api:app --reload",
                status_code=None,
            ) from exc
        except httpx.TimeoutException as exc:
            raise APIClientError(
                f"下载审计底稿超时（{path}，超时 {timeout:.0f}s），请稍后重试。",
                status_code=None,
            ) from exc
        except httpx.HTTPError as exc:
            raise APIClientError(f"网络通信异常：{exc}", status_code=None) from exc

        if not response.is_success:
            detail = self._extract_error_detail(response)
            raise APIClientError(detail, status_code=response.status_code)

        return response.content

    def list_batches(self, limit: int = 50) -> dict[str, Any]:
        """查询近期历史审计批次列表（供前端下拉选择器使用）。"""
        return self._request("GET", "/api/v1/batches", timeout=10.0, params={"limit": int(limit)})

    def export_report_docx(self, report_payload: dict[str, Any]) -> bytes:
        """无状态导出正式 Word（.docx）专项内部审计报告二进制字节流。"""
        path = "/api/v1/reports/export-docx"
        url = f"{self.base_url}{path}"
        timeout = 30.0
        try:
            with httpx.Client(transport=self._transport, timeout=timeout) as client:
                response = client.request("POST", url, json=report_payload)
        except httpx.ConnectError as exc:
            raise APIClientError(
                f"无法连接后端服务（{self.base_url}）。请先在终端启动：uvicorn src.api:app --reload",
                status_code=None,
            ) from exc
        except httpx.TimeoutException as exc:
            raise APIClientError(
                f"导出 Word 报告超时（{path}，超时 {timeout:.0f}s），请稍后重试。",
                status_code=None,
            ) from exc
        except httpx.HTTPError as exc:
            raise APIClientError(f"网络通信异常：{exc}", status_code=None) from exc

        if not response.is_success:
            detail = self._extract_error_detail(response)
            raise APIClientError(detail, status_code=response.status_code)

        return response.content

    def inspect_ingest_file(
        self,
        filename: str,
        file_bytes: bytes,
        file_kind: str = "expense",
        sheet_name: str | None = None,
        header_row_index: int | None = None,
    ) -> dict[str, Any]:
        """探测多格式账表结构并返回 Sheet 列表、字段自动映射与表内合计试算。"""
        params: dict[str, Any] = {"file_kind": file_kind}
        if sheet_name:
            params["sheet_name"] = sheet_name
        if header_row_index is not None:
            params["header_row_index"] = int(header_row_index)
        return self._request(
            "POST",
            "/api/v1/ingest/inspect",
            timeout=30.0,
            files={"file": (filename, file_bytes, _guess_upload_mime(filename))},
            params=params,
        )

    def commit_ingest_file(
        self,
        filename: str,
        file_bytes: bytes,
        sheet_name: str,
        header_row_index: int,
        column_mapping: dict[str, str],
        save_template_name: str = "",
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """按确认的字段映射提交万能导入并执行审计程序。"""
        import json as _json

        p = params or {}
        form_data: dict[str, str] = {
            "sheet_name": sheet_name,
            "header_row_index": str(int(header_row_index)),
            "column_mapping_json": _json.dumps(column_mapping, ensure_ascii=False),
            "save_template_name": save_template_name,
            "split_window_days": str(int(p.get("split_window_days", 3))),
            "split_threshold": str(p.get("split_threshold", 5000)),
            "materiality_threshold": str(p.get("materiality_threshold", 500)),
            "enable_timing_rules": "true" if p.get("enable_timing_rules", True) else "false",
            "exempt_travel_weekend": "true" if p.get("exempt_travel_weekend", True) else "false",
            "enable_keyword_rules": "true" if p.get("enable_keyword_rules", True) else "false",
            "allow_reversals": "true" if p.get("allow_reversals", True) else "false",
            "enable_fuzzy_vendor": "true" if p.get("enable_v32_precision", True) else "false",
            "duplicate_date_tolerance": "1" if p.get("enable_v32_precision", True) else "0",
            "outlier_method": "log_iqr" if p.get("enable_v32_precision", True) else "iqr",
            "min_group_size": "10" if p.get("enable_v32_precision", True) else "4",
        }
        return self._request(
            "POST",
            "/api/v1/ingest/commit",
            timeout=45.0,
            files={"file": (filename, file_bytes, _guess_upload_mime(filename))},
            data=form_data,
        )

    def list_ingest_templates(self, file_kind: str | None = None) -> dict[str, Any]:
        """查询已保存的表头导入映射模板列表。"""
        params = {"file_kind": file_kind} if file_kind else None
        return self._request("GET", "/api/v1/ingest/templates", timeout=10.0, params=params)
