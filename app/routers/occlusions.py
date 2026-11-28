"""遮挡框：按原图像素画不透明色块；补画时停用受影响的旧裁图链接。"""
from fastapi import APIRouter, Depends, HTTPException

from ..database import get_db, write_lock
from ..schemas import OcclusionIn, OcclusionOut
from ..services import (
    crop_intersects_mask,
    find_newly_covered_pixels,
    parse_hex_color,
    utcnow_iso,
    validate_box,
)

router = APIRouter(tags=["occlusions"])


def _get_image_or_404(conn, image_id: str):
    row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"图片 {image_id} 不存在")
    return row


@router.post("/images/{image_id}/occlusions", response_model=OcclusionOut,
             summary="按原图像素补画一个不透明遮挡框")
def add_occlusion(image_id: str, payload: OcclusionIn, conn=Depends(get_db)):
    with write_lock:
        image = _get_image_or_404(conn, image_id)
        img_w, img_h = image["width"], image["height"]

        try:
            validate_box(payload.x, payload.y, payload.width, payload.height,
                         img_w, img_h, "遮挡框")
            rgb = parse_hex_color(payload.color)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        color_hex = "#{:02X}{:02X}{:02X}".format(*rgb)

        # 既有遮挡框（原图像素坐标）
        existing = conn.execute(
            "SELECT x, y, width, height FROM occlusions WHERE image_id = ? ORDER BY id",
            (image_id,),
        ).fetchall()
        existing_boxes = [(r["x"], r["y"], r["width"], r["height"]) for r in existing]

        new_box = (payload.x, payload.y, payload.width, payload.height)
        newly_mask = find_newly_covered_pixels((img_w, img_h), existing_boxes, new_box)
        bbox = newly_mask.getbbox()
        if bbox is None:
            newly_pixels = 0
        else:
            # 单通道二值掩膜，灰度总和 / 255 即非零（新盖住）像素数
            from PIL import ImageStat

            newly_pixels = round(ImageStat.Stat(newly_mask.crop(bbox)).sum[0] / 255)

        created_at = utcnow_iso()
        cur = conn.execute(
            "INSERT INTO occlusions (image_id, x, y, width, height, color, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (image_id, payload.x, payload.y, payload.width, payload.height, color_hex, created_at),
        )
        occlusion_id = cur.lastrowid

        # 停用裁入了“新框中原先没盖住像素”的旧裁图；其余旧图保持可下载
        rows = conn.execute(
            "SELECT id, x, y, width, height FROM crops WHERE image_id = ? AND active = 1",
            (image_id,),
        ).fetchall()
        deactivated: list[str] = []
        for row in rows:
            crop = {"x": row["x"], "y": row["y"], "width": row["width"], "height": row["height"]}
            if crop_intersects_mask(crop, newly_mask):
                conn.execute(
                    "UPDATE crops SET active = 0, deactivated_at = ?, "
                    "deactivate_reason = 'new_occlusion_uncovered_pixels' WHERE id = ?",
                    (created_at, row["id"]),
                )
                deactivated.append(row["id"])

        conn.commit()

    return OcclusionOut(
        id=occlusion_id, image_id=image_id,
        x=payload.x, y=payload.y, width=payload.width, height=payload.height,
        color=color_hex, created_at=created_at,
        newly_covered_pixels=newly_pixels,
        deactivated_crop_ids=deactivated,
    )


@router.get("/images/{image_id}/occlusions",
            summary="查看某图当前全部遮挡框（原图像素坐标）")
def list_occlusions(image_id: str, conn=Depends(get_db)):
    _get_image_or_404(conn, image_id)
    rows = conn.execute(
        "SELECT id, image_id, x, y, width, height, color, created_at "
        "FROM occlusions WHERE image_id = ? ORDER BY id",
        (image_id,),
    ).fetchall()
    return [dict(r) for r in rows]
