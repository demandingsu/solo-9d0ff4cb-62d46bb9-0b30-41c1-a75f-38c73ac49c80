"""运行配置：所有路径都可通过 APP_DATA_DIR 环境变量改到容器挂载卷。"""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("APP_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
IMAGES_DIR = DATA_DIR / "images"
CROPS_DIR = DATA_DIR / "crops"
DB_PATH = DATA_DIR / "app.db"

# 输出尺寸上限，防止恶意超大分辨率撑爆内存
MAX_OUTPUT_DIM = 10000

# 标题位推荐：搜索区与参与计算的裁图 PNG 最长边上限（像素）
MAX_RECOMMEND_DIM = 1200


def ensure_dirs() -> None:
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    CROPS_DIR.mkdir(parents=True, exist_ok=True)
