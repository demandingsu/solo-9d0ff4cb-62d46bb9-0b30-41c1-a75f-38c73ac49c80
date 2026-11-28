"""测试夹具：用临时目录隔离 SQLite 与图片文件。"""
import importlib
import io
import sys
from pathlib import Path

import pytest
from PIL import Image

# 确保能 import 到项目包
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    # 重新导入，使 config 指向临时数据目录
    for name in list(sys.modules):
        if name == "app" or name.startswith("app."):
            del sys.modules[name]
    import app.config as config
    importlib.reload(config)
    import app.database as database
    importlib.reload(database)
    import app.services as services
    importlib.reload(services)
    import app.routers.images as r_images
    importlib.reload(r_images)
    import app.routers.occlusions as r_occ
    importlib.reload(r_occ)
    import app.routers.crops as r_crops
    importlib.reload(r_crops)
    import app.routers.title_recommendations as r_title
    importlib.reload(r_title)
    import app.title_service as title_service
    importlib.reload(title_service)
    import app.main as main
    importlib.reload(main)

    config.ensure_dirs()
    database.init_db()
    from fastapi.testclient import TestClient

    with TestClient(main.app) as c:
        yield c


def make_png(tmp_path: Path, name: str, size=(40, 20), color=(10, 120, 200, 255)) -> Path:
    """生成一张纯色 RGBA PNG 测试图。"""
    p = tmp_path / name
    Image.new("RGBA", size, color).save(p, format="PNG")
    return p


def upload(client, path: Path):
    with open(path, "rb") as fh:
        return client.post(
            "/images",
            files={"file": (path.name, fh, "image/png")},
        )


def png_bytes(size=(40, 20), color=(10, 120, 200, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, color).save(buf, format="PNG")
    return buf.getvalue()
