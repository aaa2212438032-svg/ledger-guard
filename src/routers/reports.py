"""专项内部审计报告、Excel 审计工作底稿、Word 导出与分部门问询单路由。"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Response

from src.deps import get_db_path, get_llm_client
from src.exporter import (
    build_all_departments_inquiry_zip,
    build_department_inquiry_xlsx,
    get_inquiry_departments,
)
from src.llm_client import (
    LLMClient,
    LLMConfigError,
    LLMServiceError,
    OpenAICompatibleLLMClient,
    build_local_llm_client,
    get_report_capabilities,
)
from src.report_docx import build_audit_report_docx_bytes
from src.reporter import generate_batch_report
from src.schemas import (
    BatchReportResponse,
    EvidenceRef,
    InquiryDepartmentItem,
    InquiryDepartmentsResponse,
    ReportCapabilitiesResponse,
    ReportModeOption,
    ReportVerification,
    StructuredAuditReport,
)
from src.storage import (
    batch_exists,
    get_bank_reconciliation,
    get_batch,
    get_batch_alerts,
    get_batch_expenses,
    get_batch_report,
    get_department_summary,
    init_db,
    save_batch_report,
)
from src.workpaper import build_audit_workpaper_bytes

router = APIRouter()


@router.get(
    "/api/v1/reports/capabilities",
    response_model=ReportCapabilitiesResponse,
    tags=["风险简报"],
)
def read_report_capabilities() -> ReportCapabilitiesResponse:
    """查询当前后端支持的审计报告生成模式与可用状态（绝不返回 API Key）。"""
    caps = get_report_capabilities()
    return ReportCapabilitiesResponse(
        default_mode=str(caps["default_mode"]),
        offline_available=bool(caps["offline_available"]),
        cloud_masked_available=bool(caps["cloud_masked_available"]),
        local_llm_available=bool(caps["local_llm_available"]),
        modes=[ReportModeOption(**m) for m in caps["modes"]],
    )


@router.post(
    "/api/v1/batches/{batch_id}/report",
    response_model=BatchReportResponse,
    tags=["风险简报"],
)
def create_batch_report(
    batch_id: int,
    report_mode: str = "auto",
    db_path: Path = Depends(get_db_path),
    llm_client: LLMClient = Depends(get_llm_client),
) -> BatchReportResponse:
    """为指定批次生成内部审计报告（支持 auto / offline / cloud_masked / local_llm 模式及外发三层脱敏）。"""
    if report_mode not in ("auto", "offline", "cloud_masked", "local_llm"):
        raise HTTPException(
            status_code=400,
            detail="report_mode 仅支持 'auto'、'offline'、'cloud_masked' 或 'local_llm'",
        )

    init_db(db_path)
    batch_info = get_batch(db_path, batch_id)
    if batch_info is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    summary = get_department_summary(db_path, batch_id)
    alerts = get_batch_alerts(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)
    reconciliation = get_bank_reconciliation(db_path, batch_id)

    effective_mode = report_mode
    active_client: LLMClient | None = llm_client
    if report_mode == "offline":
        effective_mode = "offline"
        active_client = None
    elif report_mode == "auto":
        if isinstance(llm_client, OpenAICompatibleLLMClient) and not llm_client.is_configured():
            effective_mode = "offline"
            active_client = None
        else:
            effective_mode = "cloud_masked"
    elif report_mode == "local_llm":
        if isinstance(llm_client, OpenAICompatibleLLMClient):
            try:
                active_client = build_local_llm_client()
            except LLMConfigError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        effective_mode = "local_llm"

    try:
        report_data = generate_batch_report(
            batch_info=batch_info,
            summary=summary,
            alerts=alerts,
            llm_client=active_client,
            expenses=expenses,
            reconciliation=reconciliation,
            report_mode=effective_mode,
        )
    except LLMConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    resp_obj = BatchReportResponse(
        batch_id=report_data["batch_id"],
        source_file=report_data["source_file"],
        model=report_data["model"],
        alert_count=report_data["alert_count"],
        report_markdown=report_data["report_markdown"],
        evidence_refs=[EvidenceRef(**ref) for ref in report_data["evidence_refs"]],
        generated_at=report_data["generated_at"],
        verification=(
            ReportVerification(**report_data["verification"])
            if report_data.get("verification") is not None
            else None
        ),
        structured_report=(
            StructuredAuditReport(**report_data["structured_report"])
            if report_data.get("structured_report") is not None
            else None
        ),
        report_mode_used=str(report_data.get("report_mode_used", effective_mode)),
        sanitized_entities_count=int(report_data.get("sanitized_entities_count", 0)),
    )
    save_batch_report(db_path, batch_id, resp_obj.model_dump())
    return resp_obj


@router.get(
    "/api/v1/batches/{batch_id}/report",
    response_model=BatchReportResponse,
    tags=["风险简报"],
)
def read_saved_batch_report(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchReportResponse:
    """读取已持久化保存的最新专项内部审计报告（无需重新调用模型）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    saved = get_batch_report(db_path, batch_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="该批次尚未保存已生成的审计报告")
    return BatchReportResponse(**saved)


@router.post(
    "/api/v1/reports/export-docx",
    tags=["审计报告"],
)
def export_report_docx(
    report_payload: dict[str, Any] = Body(...),
) -> Response:
    """无状态导出正式 Word（.docx）专项内部审计报告，不重复调用大模型。"""
    docx_bytes = build_audit_report_docx_bytes(report_payload)
    batch_id = int(report_payload.get("batch_id") or 0)
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="ledger_guard_report_batch_{batch_id}.docx"'
        },
    )


@router.get(
    "/api/v1/batches/{batch_id}/workpaper",
    tags=["审计底稿"],
)
def download_batch_workpaper(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> Response:
    """导出指定批次的 4 页签标准 Excel 审计底稿（.xlsx）。"""
    init_db(db_path)
    batch_info = get_batch(db_path, batch_id)
    if batch_info is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    departments = get_department_summary(db_path, batch_id)
    alerts = get_batch_alerts(db_path, batch_id)
    reconciliation = get_bank_reconciliation(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)

    xlsx_bytes = build_audit_workpaper_bytes(
        batch_info=batch_info,
        departments=departments,
        alerts=alerts,
        reconciliation=reconciliation,
        expenses=expenses,
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="ledger_guard_batch_{batch_id}_workpaper.xlsx"'
        },
    )


@router.get(
    "/api/v1/batches/{batch_id}/inquiries/departments",
    response_model=InquiryDepartmentsResponse,
    tags=["审计问询单"],
)
def read_inquiry_departments(
    batch_id: int,
    include_excluded: bool = False,
    db_path: Path = Depends(get_db_path),
) -> InquiryDepartmentsResponse:
    """查询指定批次存在待问询疑点的部门清单。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    alerts = get_batch_alerts(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)
    depts = get_inquiry_departments(alerts, expenses, include_excluded=include_excluded)
    return InquiryDepartmentsResponse(
        batch_id=batch_id,
        departments=[InquiryDepartmentItem(**d) for d in depts],
    )


@router.get(
    "/api/v1/batches/{batch_id}/inquiries/export",
    tags=["审计问询单"],
)
def export_department_inquiries(
    batch_id: int,
    department: str | None = None,
    include_excluded: bool = False,
    db_path: Path = Depends(get_db_path),
) -> Response:
    """按部门严格隔离导出《审计问询单》：单部门返回 .xlsx，全部门/未指定返回分部门 .zip 打包。"""
    init_db(db_path)
    batch_info = get_batch(db_path, batch_id)
    if batch_info is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    alerts = get_batch_alerts(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)
    target_dept = (department or "").strip()

    if target_dept and target_dept.upper() != "ALL":
        xlsx_bytes = build_department_inquiry_xlsx(
            batch_info=batch_info,
            department=target_dept,
            alerts=alerts,
            expenses=expenses,
            include_excluded=include_excluded,
        )
        utf8_name = quote(f"审计问询单_批次{batch_id}_{target_dept}.xlsx")
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="audit_inquiry_batch_{batch_id}.xlsx"; '
                    f"filename*=UTF-8''{utf8_name}"
                )
            },
        )

    zip_bytes = build_all_departments_inquiry_zip(
        batch_info=batch_info,
        alerts=alerts,
        expenses=expenses,
        include_excluded=include_excluded,
    )
    utf8_name = quote(f"审计问询单_批次{batch_id}_分部门打包.zip")
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="audit_inquiries_batch_{batch_id}.zip"; '
                f"filename*=UTF-8''{utf8_name}"
            )
        },
    )
