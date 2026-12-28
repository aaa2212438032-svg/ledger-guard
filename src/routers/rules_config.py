"""企业审计规则配置 CRUD 路由（分科目审批线 / 长期白名单 / 自定义敏感词）。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from src.deps import get_db_path
from src.schemas import (
    CategoryThresholdItem,
    CategoryThresholdsResponse,
    CategoryThresholdUpsertRequest,
    CustomKeywordCreateRequest,
    CustomKeywordItem,
    CustomKeywordsResponse,
    VendorWhitelistCreateRequest,
    VendorWhitelistItem,
    VendorWhitelistResponse,
)
from src.storage import (
    add_custom_keyword,
    add_vendor_whitelist,
    delete_category_threshold,
    delete_custom_keyword,
    delete_vendor_whitelist,
    init_db,
    list_category_thresholds,
    list_custom_keywords,
    list_vendor_whitelist,
    upsert_category_threshold,
)

router = APIRouter(tags=["规则配置"])


@router.get(
    "/api/v1/rules/category-thresholds",
    response_model=CategoryThresholdsResponse,
)
def read_category_thresholds(
    db_path: Path = Depends(get_db_path),
) -> CategoryThresholdsResponse:
    init_db(db_path)
    rows = list_category_thresholds(db_path)
    return CategoryThresholdsResponse(
        items=[
            CategoryThresholdItem(
                category=r["category"],
                threshold_cents=r["threshold_cents"],
                threshold=f"{r['threshold']:.2f}",
                updated_at=r["updated_at"],
            )
            for r in rows
        ]
    )


@router.put(
    "/api/v1/rules/category-thresholds",
    response_model=CategoryThresholdItem,
)
def save_category_threshold(
    payload: CategoryThresholdUpsertRequest,
    db_path: Path = Depends(get_db_path),
) -> CategoryThresholdItem:
    init_db(db_path)
    try:
        dec_val = Decimal(str(payload.threshold).strip())
        saved = upsert_category_threshold(db_path, payload.category, dec_val)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CategoryThresholdItem(
        category=saved["category"],
        threshold_cents=saved["threshold_cents"],
        threshold=f"{saved['threshold']:.2f}",
        updated_at=saved["updated_at"],
    )


@router.delete("/api/v1/rules/category-thresholds/{category}")
def remove_category_threshold_by_path(
    category: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    init_db(db_path)
    ok = delete_category_threshold(db_path, category)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到费用类别阈值：{category}")
    return {"deleted": True, "category": category}


@router.delete("/api/v1/rules/category-thresholds")
def remove_category_threshold_by_query(
    category: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return remove_category_threshold_by_path(category=category, db_path=db_path)


@router.get(
    "/api/v1/rules/whitelist",
    response_model=VendorWhitelistResponse,
)
def read_vendor_whitelist(
    db_path: Path = Depends(get_db_path),
) -> VendorWhitelistResponse:
    init_db(db_path)
    rows = list_vendor_whitelist(db_path)
    return VendorWhitelistResponse(items=[VendorWhitelistItem(**r) for r in rows])


@router.post(
    "/api/v1/rules/whitelist",
    response_model=VendorWhitelistItem,
)
def create_vendor_whitelist(
    payload: VendorWhitelistCreateRequest,
    db_path: Path = Depends(get_db_path),
) -> VendorWhitelistItem:
    init_db(db_path)
    try:
        saved = add_vendor_whitelist(
            db_path,
            vendor_name=payload.vendor_name,
            reason=payload.reason,
            added_by=payload.added_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return VendorWhitelistItem(**saved)


@router.delete("/api/v1/rules/whitelist/{entry_id}")
def remove_vendor_whitelist(
    entry_id: int,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    init_db(db_path)
    ok = delete_vendor_whitelist(db_path, entry_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到白名单记录 id={entry_id}")
    return {"deleted": True, "id": entry_id}


@router.get(
    "/api/v1/rules/keywords",
    response_model=CustomKeywordsResponse,
)
def read_custom_keywords(
    db_path: Path = Depends(get_db_path),
) -> CustomKeywordsResponse:
    init_db(db_path)
    rows = list_custom_keywords(db_path)
    return CustomKeywordsResponse(items=[CustomKeywordItem(**r) for r in rows])


@router.post(
    "/api/v1/rules/keywords",
    response_model=CustomKeywordItem,
)
def create_custom_keyword(
    payload: CustomKeywordCreateRequest,
    db_path: Path = Depends(get_db_path),
) -> CustomKeywordItem:
    init_db(db_path)
    try:
        saved = add_custom_keyword(
            db_path,
            keyword=payload.keyword,
            risk_level=payload.risk_level,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CustomKeywordItem(**saved)


@router.delete("/api/v1/rules/keywords/{keyword_id}")
def remove_custom_keyword(
    keyword_id: int,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    init_db(db_path)
    ok = delete_custom_keyword(db_path, keyword_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到自定义敏感词 id={keyword_id}")
    return {"deleted": True, "id": keyword_id}
