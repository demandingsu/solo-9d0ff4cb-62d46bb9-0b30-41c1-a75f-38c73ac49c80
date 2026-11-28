"""Pydantic 请求与响应模型（坐标全部基于原图像素）。"""
from pydantic import BaseModel, Field


class OcclusionIn(BaseModel):
    x: int = Field(..., ge=0, description="遮挡框左上角 X（原图像素）")
    y: int = Field(..., ge=0, description="遮挡框左上角 Y（原图像素）")
    width: int = Field(..., gt=0, description="遮挡框宽（像素，正整数）")
    height: int = Field(..., gt=0, description="遮挡框高（像素，正整数）")
    color: str | None = Field(None, description="#RRGGBB 不透明色块颜色，缺省黑色")


class CropIn(BaseModel):
    x: int = Field(..., ge=0, description="裁切框左上角 X（原图像素）")
    y: int = Field(..., ge=0, description="裁切框左上角 Y（原图像素）")
    width: int = Field(..., gt=0, description="裁切框宽（原图像素）")
    height: int = Field(..., gt=0, description="裁切框高（原图像素）")
    out_width: int = Field(..., gt=0, description="输出 PNG 宽（像素）")
    out_height: int = Field(..., gt=0, description="输出 PNG 高（像素）")


class ImageOut(BaseModel):
    id: str
    filename: str
    width: int
    height: int
    created_at: str


class OcclusionOut(BaseModel):
    id: int
    image_id: str
    x: int
    y: int
    width: int
    height: int
    color: str
    created_at: str
    newly_covered_pixels: int = Field(..., description="本次新框中原先没被盖住的像素数")
    deactivated_crop_ids: list[str] = Field(..., description="因此停用下载链接的旧裁图")


class CropOut(BaseModel):
    id: str
    image_id: str
    x: int
    y: int
    width: int
    height: int
    out_width: int
    out_height: int
    active: bool
    deactivate_reason: str | None
    created_at: str
    download_url: str


class CropListItem(BaseModel):
    id: str
    x: int
    y: int
    width: int
    height: int
    out_width: int
    out_height: int
    active: bool
    deactivate_reason: str | None
    created_at: str
    download_url: str
