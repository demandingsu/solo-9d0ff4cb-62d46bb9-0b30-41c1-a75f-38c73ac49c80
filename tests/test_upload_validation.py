"""上传与基础校验测试。"""
import io

from PIL import Image

from .conftest import make_png, upload


def test_upload_png_ok(client, tmp_path):
    p = make_png(tmp_path, "a.png", size=(40, 20))
    r = upload(client, p)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["width"] == 40 and body["height"] == 20
    assert body["id"] and body["filename"] == "a.png"


def test_upload_rejects_non_png(client, tmp_path):
    jpg = tmp_path / "b.jpg"
    Image.new("RGB", (8, 8), (1, 2, 3)).save(jpg, format="JPEG")
    with open(jpg, "rb") as fh:
        r = client.post("/images", files={"file": ("b.jpg", fh, "image/jpeg")})
    assert r.status_code == 400


def test_upload_rejects_fake_content_type(client):
    # content-type 谎称 PNG，实际字节是 JPEG
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(buf, format="JPEG")
    r = client.post(
        "/images",
        files={"file": ("fake.png", io.BytesIO(buf.getvalue()), "image/png")},
    )
    assert r.status_code == 400


def test_occlusion_box_out_of_bounds(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    r = client.post(f"/images/{img_id}/occlusions",
                    json={"x": 30, "y": 0, "width": 20, "height": 5})
    assert r.status_code == 400
    assert "超出原图" in r.json()["detail"]


def test_crop_box_out_of_bounds(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": 0, "y": 0, "width": 999, "height": 5,
                          "out_width": 10, "out_height": 10})
    assert r.status_code == 400


def test_bad_color_rejected(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    r = client.post(f"/images/{img_id}/occlusions",
                    json={"x": 0, "y": 0, "width": 2, "height": 2, "color": "red"})
    assert r.status_code == 400


def test_unknown_image_404(client):
    r = client.post("/images/nope/occlusions",
                    json={"x": 0, "y": 0, "width": 1, "height": 1})
    assert r.status_code == 404
