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


class BoxIn(BaseModel):
    """原图整数像素矩形框（左闭右开：覆盖 x..x+width-1）。"""
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    width: int = Field(..., gt=0)
    height: int = Field(..., gt=0)


class TitleRecommendationIn(BaseModel):
    crop_ids: list[str] = Field(
        ..., min_length=2, max_length=4,
        description="2~4 张同源裁图编号（同一原图，且互不重复）",
    )
    search_box: BoxIn = Field(..., description="原图上的标题位搜索区")
    title_width: int = Field(..., gt=0, description="标题框宽（原图像素，正整数）")
    title_height: int = Field(..., gt=0, description="标题框高（原图像素，正整数）")
    subject_boxes: list[BoxIn] = Field(
        default_factory=list, description="要避开的主体框（原图像素），标题框不得与之相交"
    )
    min_gray_diff: int = Field(
        ..., ge=0, le=255, description="最低灰度差（0~255），字色与框内像素灰度差不得低于该值"
    )


class TitleRecommendationOut(BaseModel):
    found: bool = Field(..., description="是否找到满足最低灰度差的共用标题位")
    message: str
    crop_ids: list[str] = Field(..., description="实际参与计算的有效裁图编号（按请求顺序）")
    title_box: BoxIn | None = Field(None, description="推荐标题框（原图整数坐标）；无解时为 null")
    text_color: str | None = Field(None, description="共用字色：black / white；无解时为 null")
    min_gray_diff_achieved: int | None = Field(
        None, description="所选框在全部投影框内与字色的最小灰度差；无解时为 null"
    )
    threshold: int = Field(..., description="请求要求的最低灰度差")
