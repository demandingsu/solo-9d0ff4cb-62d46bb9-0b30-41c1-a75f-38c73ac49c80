"""FastAPI 入口：活动合照遮挡与裁图服务。

流程（详见 /docs）：
1. POST /images                上传 PNG 原图
2. POST /images/{id}/occlusions 按原图像素画不透明遮挡框（可多次补画）
3. POST /images/{id}/crops      提交裁切框 + 输出尺寸，得到 PNG 下载链接
4. GET  /crops/{id}/download    下载；补画遮挡影响到的旧裁图返回 410
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .database import init_db
from .routers import crops, images, occlusions, title_recommendations


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="活动合照遮挡裁图服务",
    version="1.0.0",
    description=(
        "上传 PNG 合照 → 按**原图像素坐标**画不透明遮挡框盖住人脸 → "
        "提交裁切框与输出尺寸生成横幅/缩略图 PNG。"
        "补画遮挡框后，凡裁入了新框中**原先没盖住像素**的旧裁图，下载链接自动停用（410），"
        "其余旧图照常下载。"
    ),
    lifespan=lifespan,
)

app.include_router(images.router)
app.include_router(occlusions.router)
app.include_router(crops.router)
app.include_router(title_recommendations.router)


@app.get("/", tags=["meta"], summary="服务信息")
def root():
    return {
        "service": "photo-occlusion-crop",
        "docs": "/docs",
        "openapi": "/openapi.json",
        "health": "/health",
    }


@app.get("/health", tags=["meta"], summary="健康检查")
def health():
    return {"status": "ok"}
