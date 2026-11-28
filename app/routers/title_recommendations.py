"""标题位推荐：在多张同源裁图上找一处可共用的标题框。

流程：
1. 写锁内读原图与裁图元数据（校验同源、active、尺寸上限、框合法性）；
2. 锁外做像素级计算（不阻塞补画遮挡/停用旧裁图的写请求）；
3. 返回前在写锁内复查所选裁图是否仍 active，若期间被停用则 409 报失效编号。
"""
from fastapi import APIRouter, Depends, HTTPException

from ..config import MAX_RECOMMEND_DIM
from ..database import get_db, write_lock
from ..schemas import TitleRecommendationIn, TitleRecommendationOut
from ..services import crop_path, validate_box
from ..title_service import load_crop_grayscale, recommend_title_position

router = APIRouter(tags=["title-recommendations"])


def _get_image_or_404(conn, image_id: str):
    row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"图片 {image_id} 不存在")
    return row


def _inactive_error(inactive_ids: list[str]) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "message": "所选裁图已停用，请编辑更换裁图后重试",
            "inactive_crop_ids": inactive_ids,
        },
    )


@router.post(
    "/images/{image_id}/title-recommendations",
    response_model=TitleRecommendationOut,
    summary="在 2~4 张同源裁图上推荐各版通用的标题框位置与黑/白字色",
)
def recommend_title(image_id: str, payload: TitleRecommendationIn, conn=Depends(get_db)):
    image = _get_image_or_404(conn, image_id)
    img_w, img_h = image["width"], image["height"]

    crop_ids = payload.crop_ids
    if len(set(crop_ids)) != len(crop_ids):
        raise HTTPException(status_code=400, detail="crop_ids 不能重复")

    search = payload.search_box
    title_w, title_h = payload.title_width, payload.title_height
    try:
        validate_box(search.x, search.y, search.width, search.height,
                     img_w, img_h, "搜索区")
        if max(search.width, search.height) > MAX_RECOMMEND_DIM:
            raise ValueError(
                f"搜索区最长边不能超过 {MAX_RECOMMEND_DIM} 像素（当前 "
                f"{max(search.width, search.height)}）"
            )
        if title_w > search.width or title_h > search.height:
            raise ValueError("标题框宽/高不能超过搜索区宽/高")
        for idx, subj in enumerate(payload.subject_boxes):
            validate_box(subj.x, subj.y, subj.width, subj.height,
                         img_w, img_h, f"主体框[{idx}]")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # 1) 写锁内读元数据并做全部几何/状态校验
    with write_lock:
        crop_rows = []
        for cid in crop_ids:
            row = conn.execute("SELECT * FROM crops WHERE id = ?", (cid,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"裁图 {cid} 不存在")
            crop_rows.append(row)

        other = [r["id"] for r in crop_rows if r["image_id"] != image_id]
        if other:
            raise HTTPException(
                status_code=400,
                detail=f"裁图 {other} 不属于图片 {image_id}，推荐仅支持同一原图的同源裁图",
            )

        inactive = [r["id"] for r in crop_rows if not r["active"]]
        if inactive:
            raise _inactive_error(inactive)

        too_large = [
            r["id"] for r in crop_rows
            if max(r["out_width"], r["out_height"]) > MAX_RECOMMEND_DIM
        ]
        if too_large:
            raise HTTPException(
                status_code=400,
                detail=(f"裁图 {too_large} 输出最长边超过 {MAX_RECOMMEND_DIM} 像素，"
                        "标题位推荐不接受该尺寸"),
            )

        # 标题框必须能完整落进每张裁图：搜索区与裁框的交集要放得下标题框
        for r in crop_rows:
            ix0 = max(search.x, r["x"])
            iy0 = max(search.y, r["y"])
            ix1 = min(search.x + search.width, r["x"] + r["width"])
            iy1 = min(search.y + search.height, r["y"] + r["height"])
            if ix1 - ix0 < title_w or iy1 - iy0 < title_h:
                raise HTTPException(
                    status_code=400,
                    detail=(f"裁图 {r['id']} 与搜索区的交集放不下 {title_w}x{title_h} "
                            "的标题框，无法保证标题框完整落进每张裁图"),
                )

        crops_meta = [
            {
                "id": r["id"], "x": r["x"], "y": r["y"],
                "width": r["width"], "height": r["height"],
                "out_width": r["out_width"], "out_height": r["out_height"],
                "file_path": r["file_path"],
            }
            for r in crop_rows
        ]

    # 2) 锁外加载 PNG 并计算（不阻塞补画遮挡等写操作）
    crops_for_algo = []
    for meta in crops_meta:
        path = crop_path(meta["id"])
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"裁图 {meta['id']} 的 PNG 文件在磁盘上丢失")
        gray = load_crop_grayscale(path)
        crops_for_algo.append({**meta, "gray": gray})

    result = recommend_title_position(
        crops_for_algo,
        (search.x, search.y, search.width, search.height),
        (title_w, title_h),
        [(b.x, b.y, b.width, b.height) for b in payload.subject_boxes],
        payload.min_gray_diff,
    )

    # 3) 返回前写锁内复查：计算期间若有裁图被停用，放弃结果并报失效编号
    with write_lock:
        rows = conn.execute(
            f"SELECT id, active FROM crops WHERE id IN ({','.join('?' * len(crop_ids))})",
            crop_ids,
        ).fetchall()
        inactive_now = [r["id"] for r in rows if not r["active"]]
        if inactive_now:
            raise _inactive_error(inactive_now)

    if not result["found"]:
        if result["reason"] == "no_geometric_position":
            message = "没有共用位置：搜索区内不存在能完整落进全部裁图并避开主体的候选标题框"
        else:
            message = (f"没有共用位置：共用候选框与黑/白字色的最大灰度差仅 "
                       f"{result['best_diff']}，低于要求的 {payload.min_gray_diff}")
        return TitleRecommendationOut(
            found=False,
            message=message,
            crop_ids=crop_ids,
            title_box=None,
            text_color=None,
            min_gray_diff_achieved=None,
            threshold=payload.min_gray_diff,
        )

    tx, ty, _, _ = result["title_box"]
    return TitleRecommendationOut(
        found=True,
        message="找到满足最低灰度差的共用标题位",
        crop_ids=crop_ids,
        title_box={"x": tx, "y": ty, "width": title_w, "height": title_h},
        text_color=result["text_color"],
        min_gray_diff_achieved=result["min_gray_diff"],
        threshold=payload.min_gray_diff,
    )
