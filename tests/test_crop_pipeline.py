"""出图管线测试：先盖不透明色块 -> 再裁切（含边缘半张脸）-> 再缩放。"""
import io

from PIL import Image

from .conftest import make_png, upload


def _download(client, crop_id):
    return client.get(f"/crops/{crop_id}/download")


def _png(response) -> Image.Image:
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    return Image.open(io.BytesIO(response.content)).convert("RGBA")


def test_crop_resize_output_dimensions(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", size=(40, 20))).json()["id"]
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": 0, "y": 0, "width": 20, "height": 10,
                          "out_width": 200, "out_height": 50})
    assert r.status_code == 201, r.text
    crop_id = r.json()["id"]
    out = _png(_download(client, crop_id))
    assert out.size == (200, 50)  # 横幅缩放


def test_occlusion_is_opaque_block_inside_crop(client, tmp_path):
    # 纯蓝底，盖一个红色不透明块，裁出来对应位置必须是红色实色
    img_id = upload(client, make_png(tmp_path, "a.png", color=(0, 0, 255, 255))).json()["id"]
    r = client.post(f"/images/{img_id}/occlusions",
                    json={"x": 5, "y": 5, "width": 4, "height": 4, "color": "#FF0000"})
    assert r.status_code == 200
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": 0, "y": 0, "width": 20, "height": 20,
                          "out_width": 20, "out_height": 20})
    out = _png(_download(client, r.json()["id"]))
    px = out.load()
    assert px[5, 5] == (255, 0, 0, 255)
    assert px[8, 8] == (255, 0, 0, 255)   # 块的右下角像素
    assert px[9, 9] == (0, 0, 255, 255)   # 块外仍是底色
    assert px[4, 5] == (0, 0, 255, 255)   # 块外左侧仍是底色


def test_crop_edge_partial_face_is_covered_before_resize(client, tmp_path):
    """关键场景：人脸遮挡框比裁切框宽，裁切边缘只留下一部分脸（块），
    留下的那部分也必须先被不透明色块盖住，再缩放。"""
    img_id = upload(client, make_png(tmp_path, "a.png", color=(0, 0, 255, 255))).json()["id"]
    # 遮挡框 x=0..11（宽12），裁切框 x=0..9（宽10），边缘切掉遮挡框右侧 2px
    client.post(f"/images/{img_id}/occlusions",
                json={"x": 0, "y": 0, "width": 12, "height": 10, "color": "#00FF00"})
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": 0, "y": 0, "width": 10, "height": 10,
                          "out_width": 50, "out_height": 50})
    out = _png(_download(client, r.json()["id"]))
    px = out.load()
    # 裁入区域内所有像素都来自色块（缩放后仍应是不透明绿色），无蓝底泄漏
    assert px[0, 0] == (0, 255, 0, 255)
    assert px[49, 49] == (0, 255, 0, 255)
    assert px[25, 5] == (0, 255, 0, 255)


def test_occlusion_outside_crop_does_not_appear(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", color=(0, 0, 255, 255))).json()["id"]
    # 红块完全在裁切区域之外
    client.post(f"/images/{img_id}/occlusions",
                json={"x": 30, "y": 0, "width": 10, "height": 10, "color": "#FF0000"})
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": 0, "y": 0, "width": 10, "height": 10,
                          "out_width": 10, "out_height": 10})
    out = _png(_download(client, r.json()["id"]))
    px = out.load()
    assert px[0, 0] == (0, 0, 255, 255)


def test_new_crop_uses_all_current_occlusions(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", color=(255, 255, 255, 255))).json()["id"]
    client.post(f"/images/{img_id}/occlusions",
                json={"x": 0, "y": 0, "width": 4, "height": 4, "color": "#FF0000"})
    client.post(f"/images/{img_id}/occlusions",
                json={"x": 4, "y": 0, "width": 4, "height": 4, "color": "#00FF00"})
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": 0, "y": 0, "width": 8, "height": 4,
                          "out_width": 8, "out_height": 4})
    out = _png(_download(client, r.json()["id"]))
    px = out.load()
    assert px[0, 0] == (255, 0, 0, 255)
    assert px[7, 0] == (0, 255, 0, 255)
