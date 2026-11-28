"""补画遮挡框对旧裁图下载链接的影响（核心规则）。

规则：补画遮挡框后，旧裁图只要裁入了新框里**原先没盖住的像素**，
下载链接停用（410）；其余旧图照常下载（200）。
"""
import io

from PIL import Image

from .conftest import make_png, upload


def _new_crop(client, img_id, box, out=(10, 10)):
    x, y, w, h = box
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": x, "y": y, "width": w, "height": h,
                          "out_width": out[0], "out_height": out[1]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _add_occ(client, img_id, box, color="#000000"):
    x, y, w, h = box
    return client.post(f"/images/{img_id}/occlusions",
                       json={"x": x, "y": y, "width": w, "height": h, "color": color})


def _download_status(client, crop_id) -> int:
    return client.get(f"/crops/{crop_id}/download").status_code


def test_new_occlusion_deactivates_affected_crop_only(client, tmp_path):
    # 原图 40x20
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    crop_left = _new_crop(client, img_id, (0, 0, 10, 10))    # 左裁图
    crop_right = _new_crop(client, img_id, (20, 0, 10, 10))  # 右裁图
    assert _download_status(client, crop_left) == 200
    assert _download_status(client, crop_right) == 200

    # 新遮挡框只落在左裁图区域
    r = _add_occ(client, img_id, (2, 2, 4, 4))
    assert r.status_code == 200
    assert r.json()["deactivated_crop_ids"] == [crop_left]

    assert _download_status(client, crop_left) == 410   # 停用
    assert _download_status(client, crop_right) == 200  # 不受影响，照常下载

    # 元数据状态同步
    meta = client.get(f"/crops/{crop_left}").json()
    assert meta["active"] is False
    assert meta["deactivate_reason"] == "new_occlusion_uncovered_pixels"


def test_re_covering_already_covered_pixels_keeps_link(client, tmp_path):
    """新框完全落在旧遮挡框内（没有新盖住的像素），旧链接不停用。"""
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    crop_id = _new_crop(client, img_id, (0, 0, 20, 20))

    _add_occ(client, img_id, (0, 0, 10, 10))  # 第一块
    assert _download_status(client, crop_id) == 410  # 盖住了新像素 -> 已停用

    # 再来一张全新的裁图（对齐当前遮挡框），然后补一块完全在旧框内的遮挡
    crop_id_2 = _new_crop(client, img_id, (0, 0, 20, 20))
    r = _add_occ(client, img_id, (2, 2, 4, 4))  # 完全位于 (0,0,10,10) 内
    assert r.json()["newly_covered_pixels"] == 0
    assert r.json()["deactivated_crop_ids"] == []
    assert _download_status(client, crop_id_2) == 200  # 链接保持有效


def test_partial_overlap_only_new_pixels_trigger(client, tmp_path):
    """新框与旧遮挡框部分重叠：只有重叠区之外的“新像素”才触发停用。

    - 裁图 A 只覆盖旧框区域 -> 不受影响
    - 裁图 B 覆盖新框扩展出来的区域 -> 停用
    """
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    crop_a = _new_crop(client, img_id, (0, 0, 5, 5))    # 完全在旧框 (0,0,8,8) 内
    crop_b = _new_crop(client, img_id, (6, 0, 6, 8))    # x=6..11，覆盖新框右扩部分 x=8..11

    _add_occ(client, img_id, (0, 0, 8, 8))
    # 第一次遮挡会停用两者（都含当时未盖像素）
    assert _download_status(client, crop_a) == 410
    assert _download_status(client, crop_b) == 410

    # 重新各出一张（当前已含旧遮挡），再补部分重叠的新框 (4,0,8,8) -> 扩展到 x=11
    crop_a2 = _new_crop(client, img_id, (0, 0, 5, 5))
    crop_b2 = _new_crop(client, img_id, (6, 0, 6, 8))
    r = _add_occ(client, img_id, (4, 0, 8, 8))
    body = r.json()
    # 新像素仅 x=8..11 共 4 列 8 行；crop_b2 区域 x=6..11 完整覆盖这 4 列
    assert body["newly_covered_pixels"] == 4 * 8
    assert body["deactivated_crop_ids"] == [crop_b2]
    assert _download_status(client, crop_a2) == 200
    assert _download_status(client, crop_b2) == 410


def test_edge_partial_face_crop_deactivation(client, tmp_path):
    """裁切边缘只留下一部分脸：新框与裁切区域仅边缘相交也要停用。"""
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    crop_id = _new_crop(client, img_id, (0, 0, 10, 10))
    # 新遮挡框 x=8..15，只有 x=8,9 两列落在裁图内，且此前未盖任何像素
    r = _add_occ(client, img_id, (8, 0, 8, 8))
    assert r.json()["deactivated_crop_ids"] == [crop_id]
    assert _download_status(client, crop_id) == 410


def test_disabled_link_410_body_and_new_crop_still_works(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    old_crop = _new_crop(client, img_id, (0, 0, 10, 10))
    _add_occ(client, img_id, (0, 0, 5, 5))
    resp = client.get(f"/crops/{old_crop}/download")
    assert resp.status_code == 410
    assert resp.json()["detail"]["reason"] == "new_occlusion_uncovered_pixels"

    # 旧链接停用后，按当前遮挡框重新出图，新链接可用且像素已盖住
    new_crop = _new_crop(client, img_id, (0, 0, 10, 10))
    ok = client.get(f"/crops/{new_crop}/download")
    assert ok.status_code == 200
    out = Image.open(io.BytesIO(ok.content)).convert("RGBA")
    assert out.load()[0, 0] == (0, 0, 0, 255)  # 默认黑色不透明块


def test_occlusion_disjoint_from_crop_keeps_link(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    crop_id = _new_crop(client, img_id, (0, 0, 10, 10))
    _add_occ(client, img_id, (30, 10, 10, 10))  # 与裁图完全不相交
    assert _download_status(client, crop_id) == 200


def test_crop_list_reports_active_and_gone(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10))
    c2 = _new_crop(client, img_id, (20, 0, 10, 10))
    _add_occ(client, img_id, (0, 0, 3, 3))
    listing = client.get(f"/images/{img_id}/crops").json()
    by_id = {item["id"]: item for item in listing}
    assert by_id[c1]["active"] is False
    assert by_id[c2]["active"] is True
    assert by_id[c1]["download_url"].endswith(f"/crops/{c1}/download")
