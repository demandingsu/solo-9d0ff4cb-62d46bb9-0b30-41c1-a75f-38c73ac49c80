"""上传原图：只接受 PNG，按原图像素保存并登记。"""
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from PIL import Image, UnidentifiedImageError

from ..database import get_db
from ..schemas import ImageOut
from ..services import image_path, new_id, utcnow_iso

router = APIRouter(tags=["images"])


@router.post("/images", response_model=ImageOut, status_code=status.HTTP_201_CREATED,
             summary="上传一张 PNG 活动合照")
async def upload_image(file: UploadFile = File(..., description="必须是 PNG 图片"),
                       conn=Depends(get_db)):
    if (file.content_type or "").lower() not in ("image/png", "application/octet-stream"):
        raise HTTPException(status_code=400, detail="只接受 PNG（content-type 应为 image/png）")

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传文件为空")

    # 用 Pillow 校验确实是 PNG，并读取原图像素尺寸
    import io

    try:
        with Image.open(io.BytesIO(raw)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format != "PNG":
                raise HTTPException(status_code=400, detail="文件内容不是 PNG 格式")
            width, height = probe.size
    except UnidentifiedImageError:
        raise HTTPException(status_code=400, detail="无法识别的图片文件，要求 PNG")

    image_id = new_id()
    image_path(image_id).write_bytes(raw)  # 原始字节原样保存
    created_at = utcnow_iso()
    conn.execute(
        "INSERT INTO images (id, filename, width, height, created_at) VALUES (?, ?, ?, ?, ?)",
        (image_id, file.filename or "upload.png", width, height, created_at),
    )
    conn.commit()
    return ImageOut(id=image_id, filename=file.filename or "upload.png",
                    width=width, height=height, created_at=created_at)
