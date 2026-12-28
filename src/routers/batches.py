"""批次查询、原地重审、复核留痕、审计软归档与往来单位历史溯源路由。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException

from src.deps import (
    enrich_alerts_with_vendor_history,
    extract_primary_vendor,
    get_db_path,
    run_audit_rules_pipeline,
)
from src.schemas import (
    AlertReviewLogsResponse,
    AlertReviewRequest,
    AlertReviewResponse,
    BatchAlertsResponse,
    BatchArchiveRequest,
    BatchArchiveResponse,
    BatchAuditLogItem,
    BatchAuditLogsResponse,
    BatchExpensesResponse,
    BatchListItem,
    BatchListResponse,
    BatchMetadataResponse,
    BatchSummaryResponse,
    DeleteBatchResponse,
    DepartmentSummaryItem,
    ExpenseRecordItem,
    ReauditBatchRequest,
    ReauditBatchResponse,
    ReviewLogItem,
    VendorHistorySummary,
)
from src.storage import (
    archive_batch,
    batch_exists,
    delete_batch,
    get_alert_by_id,
    get_alert_review_logs,
    get_batch_alerts,
    get_batch_expenses,
    get_batch_metadata,
    get_department_summary,
    get_vendor_history,
    init_db,
    list_batch_audit_logs,
    list_batches,
    replace_batch_alerts,
    restore_batch,
    save_batch_metadata,
    update_alert_review,
)

router = APIRouter()


@router.get(
    "/api/v1/batches",
    response_model=BatchListResponse,
    tags=["批次查询"],
)
def read_batches(
    limit: int = 50,
    include_archived: bool = False,
    db_path: Path = Depends(get_db_path),
) -> BatchListResponse:
    """按 id 降序返回近期历史审计批次列表（默认仅在用批次，支持 include_archived=true 查看已归档批次）。"""
    init_db(db_path)
    rows = list_batches(db_path, limit=limit, include_archived=include_archived)
    return BatchListResponse(batches=[BatchListItem(**r) for r in rows])


@router.get(
    "/api/v1/batches/{batch_id}/alerts",
    response_model=BatchAlertsResponse,
    tags=["批次查询"],
)
def read_batch_alerts(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchAlertsResponse:
    """按 batch_id 查询该批次全部落库告警（附带往来单位历史确认为发现计数）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    alerts = get_batch_alerts(db_path, batch_id)
    return BatchAlertsResponse(
        batch_id=batch_id,
        alert_count=len(alerts),
        alerts=enrich_alerts_with_vendor_history(db_path, batch_id, alerts),
    )


@router.get(
    "/api/v1/batches/{batch_id}/summary",
    response_model=BatchSummaryResponse,
    tags=["批次查询"],
)
def read_batch_summary(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchSummaryResponse:
    """按 batch_id 查询该批次各部门费用 SQL 聚合汇总。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    rows = get_department_summary(db_path, batch_id)
    meta = get_batch_metadata(db_path, batch_id)
    exempt_cnt = int((meta.get("audit_params") or {}).get("whitelist_exempt_count", 0))
    return BatchSummaryResponse(
        batch_id=batch_id,
        departments=[
            DepartmentSummaryItem(
                department=row["department"],
                expense_count=row["expense_count"],
                total_amount_cents=row["total_amount_cents"],
                total_amount=f"{row['total_amount']:.2f}",
            )
            for row in rows
        ],
        whitelist_exempt_count=exempt_cnt,
    )


@router.get(
    "/api/v1/batches/{batch_id}/expenses",
    response_model=BatchExpensesResponse,
    tags=["批次查询"],
)
def read_batch_expenses(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchExpensesResponse:
    """按 batch_id 查询该批次全部合法入库的原始流水明细。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    rows = get_batch_expenses(db_path, batch_id)
    return BatchExpensesResponse(
        batch_id=batch_id,
        expense_count=len(rows),
        expenses=[
            ExpenseRecordItem(
                row_number=row["row_number"],
                voucher_id=row["voucher_id"],
                expense_date=row["expense_date"],
                department=row["department"],
                category=row["category"],
                vendor=row["vendor"],
                amount_cents=row["amount_cents"],
                amount=f"{row['amount']:.2f}",
                note=row["note"],
            )
            for row in rows
        ],
    )


@router.get(
    "/api/v1/batches/{batch_id}/metadata",
    response_model=BatchMetadataResponse,
    tags=["审计排查"],
)
def read_batch_metadata(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchMetadataResponse:
    """读取批次持久化元数据（剔除记录、红字冲销、跳过程序、审计参数与白名单豁免数）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    meta = get_batch_metadata(db_path, batch_id)
    exempt_cnt = int((meta.get("audit_params") or {}).get("whitelist_exempt_count", 0))
    return BatchMetadataResponse(**meta, whitelist_exempt_count=exempt_cnt)


@router.delete(
    "/api/v1/batches/{batch_id}",
    response_model=DeleteBatchResponse,
    tags=["审计排查"],
)
def remove_batch(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> DeleteBatchResponse:
    """删除指定历史审计批次及其全部关联数据。"""
    init_db(db_path)
    ok = delete_batch(db_path, batch_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    return DeleteBatchResponse(deleted=True, batch_id=batch_id)


@router.post(
    "/api/v1/batches/{batch_id}/archive",
    response_model=BatchArchiveResponse,
    tags=["审计排查"],
)
def archive_existing_batch(
    batch_id: int,
    payload: BatchArchiveRequest | None = Body(default=None),
    db_path: Path = Depends(get_db_path),
) -> BatchArchiveResponse:
    """软归档指定审计批次（移出日常列表，完整保留数据并写入只追加留痕）。"""
    init_db(db_path)
    req = payload or BatchArchiveRequest()
    res = archive_batch(db_path, batch_id, operator=req.operator, reason=req.reason)
    if res is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    return BatchArchiveResponse(**res)


@router.post(
    "/api/v1/batches/{batch_id}/restore",
    response_model=BatchArchiveResponse,
    tags=["审计排查"],
)
def restore_archived_batch(
    batch_id: int,
    payload: BatchArchiveRequest | None = Body(default=None),
    db_path: Path = Depends(get_db_path),
) -> BatchArchiveResponse:
    """从归档箱恢复指定历史审计批次并写入只追加留痕。"""
    init_db(db_path)
    req = payload or BatchArchiveRequest()
    res = restore_batch(db_path, batch_id, operator=req.operator, reason=req.reason)
    if res is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    return BatchArchiveResponse(**res)


@router.get(
    "/api/v1/batches/{batch_id}/audit-logs",
    response_model=BatchAuditLogsResponse,
    tags=["批次查询"],
)
def read_single_batch_audit_logs(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchAuditLogsResponse:
    """查询指定批次的生命周期留痕轨迹。"""
    init_db(db_path)
    logs = list_batch_audit_logs(db_path, batch_id=batch_id, limit=200)
    return BatchAuditLogsResponse(logs=[BatchAuditLogItem(**it) for it in logs])


@router.get(
    "/api/v1/audit-logs/batches",
    response_model=BatchAuditLogsResponse,
    tags=["批次查询"],
)
def read_all_batch_audit_logs(
    limit: int = 100,
    db_path: Path = Depends(get_db_path),
) -> BatchAuditLogsResponse:
    """查询全站批次生命周期不可变留痕日志。"""
    init_db(db_path)
    logs = list_batch_audit_logs(db_path, batch_id=None, limit=limit)
    return BatchAuditLogsResponse(logs=[BatchAuditLogItem(**it) for it in logs])


@router.post(
    "/api/v1/batches/{batch_id}/reaudit",
    response_model=ReauditBatchResponse,
    tags=["审计排查"],
)
def reaudit_existing_batch(
    batch_id: int,
    payload: ReauditBatchRequest,
    db_path: Path = Depends(get_db_path),
) -> ReauditBatchResponse:
    """对已入库批次原地按新参数重新执行审计规则（无需重新上传文件）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    if payload.split_window_days < 1 or payload.split_window_days > 30:
        raise HTTPException(status_code=400, detail="split_window_days 必须在 1 到 30 之间")
    try:
        split_threshold = Decimal(str(payload.split_threshold))
        materiality_threshold = Decimal(str(payload.materiality_threshold))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="金额参数格式无效") from exc
    if split_threshold <= 0:
        raise HTTPException(status_code=400, detail="split_threshold 必须大于 0")
    if materiality_threshold < 0:
        raise HTTPException(status_code=400, detail="materiality_threshold 不能小于 0")
    if payload.outlier_method not in ("iqr", "log_iqr"):
        raise HTTPException(status_code=400, detail="outlier_method 仅支持 'iqr' 或 'log_iqr'")

    meta = get_batch_metadata(db_path, batch_id)
    prev_params = meta.get("audit_params") or {}
    has_vendor = bool(prev_params.get("has_vendor", True))
    has_date = bool(prev_params.get("has_date", True))
    has_note = bool(prev_params.get("has_note", True))

    paired_orig_keys: set[tuple[str, int]] = set()
    for pair in meta.get("reversal_pairs") or []:
        orig_vid = str(pair.get("original_voucher_id") or "").strip()
        orig_row = pair.get("original_row_number")
        if orig_vid and orig_row is not None:
            try:
                paired_orig_keys.add((orig_vid, int(orig_row)))
            except (TypeError, ValueError):
                pass

    raw_expenses = get_batch_expenses(db_path, batch_id)
    if paired_orig_keys:
        active_records = [
            rec
            for rec in raw_expenses
            if (str(rec.get("voucher_id") or "").strip(), int(rec.get("row_number", -1)))
            not in paired_orig_keys
        ]
    else:
        active_records = raw_expenses

    storage_alerts, whitelist_exempt_count = run_audit_rules_pipeline(
        db_path,
        active_records,
        split_window_days=payload.split_window_days,
        split_threshold=split_threshold,
        materiality_threshold=materiality_threshold,
        enable_timing_rules=payload.enable_timing_rules,
        enable_keyword_rules=payload.enable_keyword_rules,
        enable_fuzzy_vendor=payload.enable_fuzzy_vendor,
        duplicate_date_tolerance=payload.duplicate_date_tolerance,
        outlier_method=payload.outlier_method,
        min_group_size=max(4, payload.min_group_size),
        exempt_travel_weekend=payload.exempt_travel_weekend,
        enable_near_threshold=payload.enable_near_threshold,
        near_threshold_min_count=payload.near_threshold_min_count,
        has_vendor=has_vendor,
        has_date=has_date,
        has_note=has_note,
    )
    saved_alerts = replace_batch_alerts(db_path, batch_id, storage_alerts)
    params_dict = {
        "split_window_days": payload.split_window_days,
        "materiality_threshold": str(materiality_threshold),
        "enable_timing_rules": payload.enable_timing_rules,
        "enable_keyword_rules": payload.enable_keyword_rules,
        "enable_fuzzy_vendor": payload.enable_fuzzy_vendor,
        "duplicate_date_tolerance": payload.duplicate_date_tolerance,
        "outlier_method": payload.outlier_method,
        "min_group_size": max(4, payload.min_group_size),
        "split_threshold": str(split_threshold),
        "exempt_travel_weekend": payload.exempt_travel_weekend,
        "enable_near_threshold": payload.enable_near_threshold,
        "near_threshold_min_count": payload.near_threshold_min_count,
        "whitelist_exempt_count": whitelist_exempt_count,
        "has_vendor": has_vendor,
        "has_date": has_date,
        "has_note": has_note,
    }
    save_batch_metadata(db_path, batch_id, audit_params=params_dict)
    return ReauditBatchResponse(
        batch_id=batch_id,
        alert_count=len(saved_alerts),
        alerts=enrich_alerts_with_vendor_history(db_path, batch_id, saved_alerts),
        audit_params=params_dict,
        whitelist_exempt_count=whitelist_exempt_count,
    )


@router.post(
    "/api/v1/batches/{batch_id}/rerun-rules",
    response_model=ReauditBatchResponse,
    tags=["规则配置"],
)
def rerun_batch_rules(
    batch_id: int,
    payload: ReauditBatchRequest | None = Body(default=None),
    db_path: Path = Depends(get_db_path),
) -> ReauditBatchResponse:
    """调整分科目审批线/白名单/自定义敏感词后，基于原表重算当前批次疑点（无需重新上传文件）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    if payload is None:
        meta = get_batch_metadata(db_path, batch_id)
        p = meta.get("audit_params") or {}
        payload = ReauditBatchRequest(
            split_window_days=int(p.get("split_window_days", 3)),
            materiality_threshold=str(p.get("materiality_threshold", "500")),
            enable_timing_rules=bool(p.get("enable_timing_rules", True)),
            enable_keyword_rules=bool(p.get("enable_keyword_rules", True)),
            enable_fuzzy_vendor=bool(p.get("enable_fuzzy_vendor", True)),
            duplicate_date_tolerance=int(p.get("duplicate_date_tolerance", 1)),
            outlier_method=str(p.get("outlier_method", "log_iqr")),
            min_group_size=max(4, int(p.get("min_group_size", 5))),
            split_threshold=str(p.get("split_threshold", "5000")),
            exempt_travel_weekend=bool(p.get("exempt_travel_weekend", False)),
            enable_near_threshold=bool(p.get("enable_near_threshold", True)),
            near_threshold_min_count=int(p.get("near_threshold_min_count", 2)),
        )
    return reaudit_existing_batch(batch_id=batch_id, payload=payload, db_path=db_path)


@router.patch(
    "/api/v1/alerts/{alert_id}/review",
    response_model=AlertReviewResponse,
    tags=["告警复核"],
)
def review_alert(
    alert_id: int,
    payload: AlertReviewRequest,
    db_path: Path = Depends(get_db_path),
) -> AlertReviewResponse:
    """更新单条审计告警的人工复核状态、复核人与核查说明并留痕时间戳。"""
    init_db(db_path)
    existing = get_alert_by_id(db_path, alert_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"未找到告警 alert_id={alert_id}")

    try:
        updated = update_alert_review(
            db_path=db_path,
            alert_id=alert_id,
            review_status=payload.review_status,
            reviewer=payload.reviewer,
            review_comment=payload.review_comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if updated is None:
        raise HTTPException(status_code=404, detail=f"未找到告警 alert_id={alert_id}")
    vendor_name = extract_primary_vendor(updated.get("details") or {})
    vh = (
        VendorHistorySummary(
            **get_vendor_history(
                db_path, vendor_name, exclude_batch_id=int(updated["batch_id"])
            )
        )
        if vendor_name
        else None
    )
    return AlertReviewResponse(**updated, vendor_history=vh)


@router.get(
    "/api/v1/alerts/{alert_id}/logs",
    response_model=AlertReviewLogsResponse,
    tags=["复核留痕"],
)
def read_alert_review_logs(
    alert_id: int,
    db_path: Path = Depends(get_db_path),
) -> AlertReviewLogsResponse:
    """只读查询指定疑点的不可变复核轨迹。"""
    init_db(db_path)
    if get_alert_by_id(db_path, alert_id) is None:
        raise HTTPException(status_code=404, detail=f"未找到告警 alert_id={alert_id}")
    logs = get_alert_review_logs(db_path, alert_id)
    return AlertReviewLogsResponse(
        alert_id=alert_id,
        logs=[ReviewLogItem(**r) for r in logs],
    )


@router.get(
    "/api/v1/vendors/history",
    response_model=VendorHistorySummary,
    tags=["持续审计"],
)
def read_vendor_history(
    vendor_name: str,
    exclude_batch_id: int | None = None,
    db_path: Path = Depends(get_db_path),
) -> VendorHistorySummary:
    """按规范化往来单位名查询非当前历史批次中被“确认为发现”的次数与批次数。"""
    init_db(db_path)
    hist = get_vendor_history(db_path, vendor_name=vendor_name, exclude_batch_id=exclude_batch_id)
    return VendorHistorySummary(**hist)
