"""裁图：提交裁切框与输出尺寸，生成 PNG 下载链接；停用链接返回 410。"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse

from ..config import MAX_OUTPUT_DIM
from ..database import get_db, write_lock
from ..schemas import CropIn, CropListItem, CropOut
from ..services import (
    crop_path,
    list_occlusions,
    render_crop_image,
    utcnow_iso,
    validate_box,
)

router = APIRouter(tags=["crops"])


def _get_image_or_404(conn, image_id: str):
    row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"图片 {image_id} 不存在")
    return row


def _download_url(crop_id: str) -> str:
    return f"/crops/{crop_id}/download"


@router.post("/images/{image_id}/crops", response_model=CropOut,
             status_code=status.HTTP_201_CREATED,
             summary="提交裁切框和输出尺寸，生成 PNG 裁图")
def create_crop(image_id: str, payload: CropIn, conn=Depends(get_db)):
    with write_lock:
        image = _get_image_or_404(conn, image_id)
        img_w, img_h = image["width"], image["height"]

        try:
            validate_box(payload.x, payload.y, payload.width, payload.height,
                         img_w, img_h, "裁切框")
            if payload.out_width > MAX_OUTPUT_DIM or payload.out_height > MAX_OUTPUT_DIM:
                raise ValueError(f"输出尺寸单边不能超过 {MAX_OUTPUT_DIM} 像素")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        # 新裁图始终使用当前全部遮挡框
        occlusions = list_occlusions(conn, image_id)
        crop_id, path = render_crop_image(
            image_id,
            occlusions,
            (payload.x, payload.y, payload.width, payload.height),
            (payload.out_width, payload.out_height),
        )
        created_at = utcnow_iso()
        conn.execute(
            "INSERT INTO crops (id, image_id, x, y, width, height, out_width, out_height, "
            "file_path, active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (crop_id, image_id, payload.x, payload.y, payload.width, payload.height,
             payload.out_width, payload.out_height, str(path), created_at),
        )
        conn.commit()

    return CropOut(
        id=crop_id, image_id=image_id,
        x=payload.x, y=payload.y, width=payload.width, height=payload.height,
        out_width=payload.out_width, out_height=payload.out_height,
        active=True, deactivate_reason=None, created_at=created_at,
        download_url=_download_url(crop_id),
    )


@router.get("/images/{image_id}/crops", response_model=list[CropListItem],
            summary="列出某图全部裁图（含已停用）")
def list_crops(image_id: str, conn=Depends(get_db)):
    _get_image_or_404(conn, image_id)
    rows = conn.execute(
        "SELECT * FROM crops WHERE image_id = ? ORDER BY created_at, id", (image_id,)
    ).fetchall()
    return [
        CropListItem(
            id=r["id"], x=r["x"], y=r["y"], width=r["width"], height=r["height"],
            out_width=r["out_width"], out_height=r["out_height"],
            active=bool(r["active"]), deactivate_reason=r["deactivate_reason"],
            created_at=r["created_at"], download_url=_download_url(r["id"]),
        )
        for r in rows
    ]


@router.get("/crops/{crop_id}", response_model=CropOut, summary="查看单张裁图状态")
def get_crop(crop_id: str, conn=Depends(get_db)):
    r = conn.execute("SELECT * FROM crops WHERE id = ?", (crop_id,)).fetchone()
    if r is None:
        raise HTTPException(status_code=404, detail="裁图不存在")
    return CropOut(
        id=r["id"], image_id=r["image_id"], x=r["x"], y=r["y"],
        width=r["width"], height=r["height"],
        out_width=r["out_width"], out_height=r["out_height"],
        active=bool(r["active"]), deactivate_reason=r["deactivate_reason"],
        created_at=r["created_at"], download_url=_download_url(r["id"]),
    )


@router.get("/crops/{crop_id}/download", summary="下载裁图 PNG；已停用返回 410")
def download_crop(crop_id: str, conn=Depends(get_db)):
    r = conn.execute("SELECT * FROM crops WHERE id = ?", (crop_id,)).fetchone()
    if r is None:
        raise HTTPException(status_code=404, detail="裁图不存在")
    if not r["active"]:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail={
                "message": "该裁图下载链接已停用：后补的遮挡框盖住了它裁入区域中原先未遮挡的像素",
                "deactivated_at": r["deactivated_at"],
                "reason": r["deactivate_reason"],
            },
        )
    path = crop_path(crop_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="裁图文件在磁盘上丢失")
    return FileResponse(
        path, media_type="image/png",
        filename=f"crop_{crop_id}.png",
        headers={"Content-Disposition": f'attachment; filename="crop_{crop_id}.png"'},
    )
