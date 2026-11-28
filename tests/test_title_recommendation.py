"""标题位推荐 API 与核心算法测试。

覆盖：
- project_title_box：横纵独立缩放、非整除比例的 floor/ceil 取整、像素区间不含右下边界；
- 灰度差：白底合成（透明 PNG）、Pillow L 灰度、黑/白字色选择、最小灰度差达标/不达标；
- 几何：整数标题框、搜索区内、完整落进每张裁图、主体框避让；
- 停用：请求时已停用 409、计算期间被停用 409 且报出失效编号；
- 校验：数量/重复/同源/404/搜索区上限 1200/标题大于搜索区；
- 性能：1200 最长边下不逐个候选框重扫，耗时可控。
"""
import threading
import time

import numpy as np
from PIL import Image

from app.title_service import (
    load_crop_grayscale,
    project_title_box,
    recommend_title_position,
)

from .conftest import make_png, upload


# --------------------------------------------------------------------------
# 辅助
# --------------------------------------------------------------------------

def _gray_image(tmp_path, name, size, pixels):
    """pixels: dict[(x,y)] -> 0..255 灰度，默认 255 白底。存为 RGBA PNG。"""
    w, h = size
    img = Image.new("RGBA", size, (255, 255, 255, 255))
    px = img.load()
    for (x, y), g in pixels.items():
        px[x, y] = (g, g, g, 255)
    p = tmp_path / name
    img.save(p, format="PNG")
    return p


def _new_crop(client, img_id, box, out):
    x, y, w, h = box
    r = client.post(f"/images/{img_id}/crops",
                    json={"x": x, "y": y, "width": w, "height": h,
                          "out_width": out[0], "out_height": out[1]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _recommend(client, img_id, crop_ids, search, title_size,
               subjects=None, min_diff=0):
    return client.post(
        f"/images/{img_id}/title-recommendations",
        json={
            "crop_ids": crop_ids,
            "search_box": {"x": search[0], "y": search[1],
                           "width": search[2], "height": search[3]},
            "title_width": title_size[0],
            "title_height": title_size[1],
            "subject_boxes": [
                {"x": b[0], "y": b[1], "width": b[2], "height": b[3]}
                for b in (subjects or [])
            ],
            "min_gray_diff": min_diff,
        },
    )


# --------------------------------------------------------------------------
# 投影：横纵独立缩放 + floor/ceil
# --------------------------------------------------------------------------

def test_project_title_box_integer_scaling_floor_ceil():
    # 裁框 10x10 -> 输出 40x20：sx=4, sy=2
    crop = {"x": 100, "y": 200, "width": 10, "height": 10,
            "out_width": 40, "out_height": 20}
    # 标题框相对裁框原点偏移 (2,3) 大小 (4,5)
    # x: floor(2*4)=8, ceil(6*4)=24；y: floor(3*2)=6, ceil(8*2)=16
    assert project_title_box((102, 203, 4, 5), crop) == (8, 6, 24, 16)


def test_project_title_box_non_divisible_scale_rounding():
    # 裁框宽 3 -> 输出宽 2，sx=2/3。像素区间不含右边界
    crop = {"x": 0, "y": 0, "width": 3, "height": 1,
            "out_width": 2, "out_height": 1}
    # 标题框宽 1，位于原图 x=1：左 floor(1*2/3)=0，右 ceil(2*2/3)=ceil(4/3)=2
    assert project_title_box((1, 0, 1, 1), crop) == (0, 0, 2, 1)
    # 标题框宽 2，x=0..1：左 0，右 ceil(2*2/3)=2
    assert project_title_box((0, 0, 2, 1), crop) == (0, 0, 2, 1)
    # 标题框就是整个裁框：必须覆盖整个输出
    assert project_title_box((0, 0, 3, 1), crop) == (0, 0, 2, 1)


def test_project_title_box_upscale_xy_independent():
    # 横纵比例不同，验证互不干扰
    crop = {"x": 5, "y": 7, "width": 8, "height": 6,
            "out_width": 12, "out_height": 30}
    x0, y0, x1, y1 = project_title_box((5, 7, 8, 6), crop)
    assert (x0, y0, x1, y1) == (0, 0, 12, 30)


# --------------------------------------------------------------------------
# 灰度差与字色
# --------------------------------------------------------------------------

def test_white_text_on_dark_region_and_black_on_light(client, tmp_path):
    # 原图 20x10：左半灰 200（亮），右半灰 40（暗）
    pixels = {}
    for x in range(10):
        for y in range(10):
            pixels[(x, y)] = 200
    for x in range(10, 20):
        for y in range(10):
            pixels[(x, y)] = 40
    img_id = upload(client, _gray_image(tmp_path, "g.png", (20, 10), pixels)).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 20, 10), (20, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))  # 只含亮区，放大 2 倍

    # 搜索区限制在暗区（两张裁图的交集只有 x=0..9，暗区 x=10..19 不在 c2 内，
    # 因此这里搜索全图，让算法在共用可行域里挑差值最大的）
    r = _recommend(client, img_id, [c1, c2], (0, 0, 10, 10), (2, 2), min_diff=100)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["found"] is True
    # c2 只有亮区 -> 可行标题框全在亮区 -> 黑字，灰度差 200
    assert body["text_color"] == "black"
    assert body["min_gray_diff_achieved"] == 200
    tb = body["title_box"]
    assert tb["x"] + 2 <= 10 and tb["y"] + 2 <= 10


def test_white_text_chosen_when_only_dark_feasible(client, tmp_path):
    # 两张裁图共用区域只有暗区（灰 30）
    pixels = {(x, y): 30 for x in range(12) for y in range(10)}
    img_id = upload(client, _gray_image(tmp_path, "d.png", (12, 10), pixels)).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 12, 10), (12, 10))
    c2 = _new_crop(client, img_id, (2, 0, 10, 10), (20, 20))
    r = _recommend(client, img_id, [c1, c2], (2, 0, 10, 10), (2, 2), min_diff=100)
    body = r.json()
    assert body["found"] is True
    assert body["text_color"] == "white"
    assert body["min_gray_diff_achieved"] == 255 - 30  # 225


def test_min_gray_diff_not_met_returns_no_position(client, tmp_path):
    # 灰 128 的中灰底：黑/白字最大差值都只有 127，要求 200 必无解
    pixels = {(x, y): 128 for x in range(10) for y in range(10)}
    img_id = upload(client, _gray_image(tmp_path, "m.png", (10, 10), pixels)).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))
    r = _recommend(client, img_id, [c1, c2], (0, 0, 10, 10), (2, 2), min_diff=200)
    assert r.status_code == 200
    body = r.json()
    assert body["found"] is False
    assert body["title_box"] is None and body["text_color"] is None
    assert "没有共用位置" in body["message"]
    # 放宽到 127 应有解
    r2 = _recommend(client, img_id, [c1, c2], (0, 0, 10, 10), (2, 2), min_diff=127)
    assert r2.json()["found"] is True


def test_transparent_png_composited_on_white_background(tmp_path):
    # 全透明 PNG：白底合成后灰度应为 255
    p = tmp_path / "t.png"
    Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(p, format="PNG")
    gray = load_crop_grayscale(p)
    assert gray.shape == (4, 4)
    assert int(gray.min()) == 255 and int(gray.max()) == 255


def test_recommendation_uses_pil_l_grayscale_values(client, tmp_path):
    # 纯红 (255,0,0)：Pillow L = round(0.299*255)=76
    p = tmp_path / "red.png"
    img = Image.new("RGBA", (10, 10), (255, 0, 0, 255))
    img.save(p, format="PNG")
    img_id = upload(client, p).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (15, 15))
    r = _recommend(client, img_id, [c1, c2], (0, 0, 10, 10), (2, 2), min_diff=0)
    body = r.json()
    assert body["found"] is True
    # 红底灰度 76：白字差 179 > 黑字差 76
    assert body["text_color"] == "white"
    assert body["min_gray_diff_achieved"] == 255 - 76


# --------------------------------------------------------------------------
# 几何：搜索区 / 完整落入每张裁图 / 主体避让 / 整数坐标
# --------------------------------------------------------------------------

def test_title_box_must_fully_fit_every_crop(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", size=(40, 20))).json()["id"]
    c_full = _new_crop(client, img_id, (0, 0, 40, 20), (40, 20))
    c_left = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    # 搜索区比左侧裁图大，且标题框放不进交集 -> 400
    r = _recommend(client, img_id, [c_full, c_left], (0, 0, 40, 20), (12, 12))
    assert r.status_code == 400
    assert "交集放不下" in r.json()["detail"]
    # 放得下时可行，且推荐框必然完整落在左侧裁图 (0,0,10,10) 内
    r2 = _recommend(client, img_id, [c_full, c_left], (0, 0, 40, 20), (4, 4))
    assert r2.status_code == 200
    tb = r2.json()["title_box"]
    assert tb["x"] + 4 <= 10 and tb["y"] + 4 <= 10


def test_subject_boxes_are_avoided(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", size=(20, 10),
                                     color=(255, 255, 255, 255))).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 20, 10), (20, 10))
    c2 = _new_crop(client, img_id, (0, 0, 20, 10), (40, 20))
    # 主体框覆盖最上最左的候选 (0,0,2,2)，推荐应跳到下一个可行位置
    r = _recommend(client, img_id, [c1, c2], (0, 0, 20, 10), (2, 2),
                   subjects=[(0, 0, 2, 2)])
    tb = r.json()["title_box"]
    # 不得与主体框相交
    assert not (tb["x"] < 2 and tb["x"] + 2 > 0 and tb["y"] < 2 and tb["y"] + 2 > 0)


def test_subject_box_covers_whole_search_no_position(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", size=(10, 10),
                                     color=(255, 255, 255, 255))).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (12, 12))
    # 主体框完整覆盖搜索区（并向外扩一圈）：搜索区内任何 2x2 标题框都与之相交 -> 无解
    r = _recommend(client, img_id, [c1, c2], (1, 1, 6, 6), (2, 2),
                   subjects=[(0, 0, 10, 10)])
    assert r.json()["found"] is False


def test_integer_coordinates_enforced_by_schema(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))
    r = client.post(f"/images/{img_id}/title-recommendations", json={
        "crop_ids": [c1, c2],
        "search_box": {"x": 0.5, "y": 0, "width": 10, "height": 10},
        "title_width": 2, "title_height": 2, "min_gray_diff": 0,
    })
    assert r.status_code == 422  # Pydantic 整数校验


# --------------------------------------------------------------------------
# 停用竞态
# --------------------------------------------------------------------------

def test_already_deactivated_crop_rejected_with_ids(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))
    client.post(f"/images/{img_id}/occlusions",
                json={"x": 0, "y": 0, "width": 2, "height": 2})  # 停用全部旧裁图
    r = _recommend(client, img_id, [c1, c2], (0, 0, 10, 10), (2, 2))
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert set(detail["inactive_crop_ids"]) == {c1, c2}
    assert "更换裁图" in detail["message"]


def test_deactivation_during_computation_returns_409(client, tmp_path, monkeypatch):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))

    import app.routers.title_recommendations as router_mod

    real_algo = router_mod.recommend_title_position

    def slow_algo(crops, *args, **kwargs):
        # 模拟推荐计算进行中，另一请求补画遮挡并停用了 c1
        client.post(f"/images/{img_id}/occlusions",
                    json={"x": 0, "y": 0, "width": 1, "height": 1})
        return real_algo(crops, *args, **kwargs)

    monkeypatch.setattr(router_mod, "recommend_title_position", slow_algo)
    r = _recommend(client, img_id, [c1, c2], (0, 0, 10, 10), (2, 2))
    assert r.status_code == 409
    assert c1 in r.json()["detail"]["inactive_crop_ids"]


def test_occlusion_request_not_blocked_by_recommendation(client, tmp_path, monkeypatch):
    """补画遮挡不等推荐算完：推荐计算挂起时，遮挡请求仍能立即提交成功。"""
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))

    import app.routers.title_recommendations as router_mod

    entered = threading.Event()
    release = threading.Event()

    def hanging_algo(crops, *args, **kwargs):
        entered.set()
        release.wait(timeout=10)
        return None  # 路由复查先于结果使用触发 409

    monkeypatch.setattr(router_mod, "recommend_title_position", hanging_algo)

    result = {}

    def run_rec():
        result["rec"] = _recommend(client, img_id, [c1, c2], (0, 0, 10, 10), (2, 2))

    t = threading.Thread(target=run_rec)
    t.start()
    assert entered.wait(timeout=5)
    # 推荐卡在像素计算阶段时，补画遮挡应立刻成功（写锁未被推荐持有）
    start = time.monotonic()
    occ = client.post(f"/images/{img_id}/occlusions",
                      json={"x": 5, "y": 5, "width": 1, "height": 1})
    elapsed = time.monotonic() - start
    release.set()
    t.join(timeout=10)
    assert occ.status_code == 200
    assert elapsed < 3.0
    assert result["rec"].status_code == 409


# --------------------------------------------------------------------------
# 入参校验
# --------------------------------------------------------------------------

def test_crop_count_must_be_2_to_4(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    r1 = _recommend(client, img_id, [c1], (0, 0, 10, 10), (2, 2))
    assert r1.status_code == 422  # min_length
    ids = [c1]
    for _ in range(4):
        ids.append(_new_crop(client, img_id, (0, 0, 10, 10), (10, 10)))
    r2 = _recommend(client, img_id, ids, (0, 0, 10, 10), (2, 2))
    assert r2.status_code == 422  # max_length=4 -> 5 张被拒


def test_duplicate_crop_ids_rejected(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    r = _recommend(client, img_id, [c1, c1], (0, 0, 10, 10), (2, 2))
    assert r.status_code == 400 and "重复" in r.json()["detail"]


def test_cross_image_crop_rejected(client, tmp_path):
    id1 = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    id2 = upload(client, make_png(tmp_path, "b.png")).json()["id"]
    c1 = _new_crop(client, id1, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, id2, (0, 0, 10, 10), (10, 10))
    r = _recommend(client, id1, [c1, c2], (0, 0, 10, 10), (2, 2))
    assert r.status_code == 400 and "同源" in r.json()["detail"]


def test_unknown_image_and_crop_404(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    r_img = _recommend(client, "nope", [c1, c1], (0, 0, 10, 10), (2, 2))
    assert r_img.status_code == 404
    r_crop = _recommend(client, img_id, [c1, "nope"], (0, 0, 10, 10), (2, 2))
    assert r_crop.status_code == 404


def test_title_larger_than_search_rejected(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))
    r = _recommend(client, img_id, [c1, c2], (0, 0, 5, 5), (6, 2))
    assert r.status_code == 400 and "搜索区" in r.json()["detail"]


def test_search_box_out_of_bounds_rejected(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", size=(40, 20))).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))
    r = _recommend(client, img_id, [c1, c2], (30, 0, 20, 5), (2, 2))
    assert r.status_code == 400 and "超出原图" in r.json()["detail"]


def test_crop_output_longer_than_1200_rejected(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png", size=(40, 20))).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c_big = _new_crop(client, img_id, (0, 0, 10, 10), (1201, 10))  # 最长边 1201
    r = _recommend(client, img_id, [c1, c_big], (0, 0, 10, 10), (2, 2))
    assert r.status_code == 400 and "1200" in r.json()["detail"]


def test_search_box_longer_than_1200_rejected(client, tmp_path):
    # 原图 1201 宽；裁图本身不超限，但搜索区最长边 1201 -> 拒绝
    p = tmp_path / "wide.png"
    Image.new("RGBA", (1201, 10), (255, 255, 255, 255)).save(p, format="PNG")
    img_id = upload(client, p).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 1201, 10), (1000, 10))
    c2 = _new_crop(client, img_id, (0, 0, 1201, 10), (800, 10))
    r = _recommend(client, img_id, [c1, c2], (0, 0, 1201, 10), (4, 4))
    assert r.status_code == 400 and "1200" in r.json()["detail"]


def test_min_gray_diff_bounds(client, tmp_path):
    img_id = upload(client, make_png(tmp_path, "a.png")).json()["id"]
    c1 = _new_crop(client, img_id, (0, 0, 10, 10), (10, 10))
    c2 = _new_crop(client, img_id, (0, 0, 10, 10), (20, 20))
    r = client.post(f"/images/{img_id}/title-recommendations", json={
        "crop_ids": [c1, c2],
        "search_box": {"x": 0, "y": 0, "width": 10, "height": 10},
        "title_width": 2, "title_height": 2, "min_gray_diff": 256,
    })
    assert r.status_code == 422


# --------------------------------------------------------------------------
# 性能：1200 最长边，候选约 144 万，不逐候选重扫
# --------------------------------------------------------------------------

def test_performance_1200_search_region(tmp_path):
    rng = np.random.default_rng(42)
    side = 1200
    # 随机底图 + 左上 300x300 纯白平整区，保证存在高灰度差的可行标题位
    gray = rng.integers(0, 256, size=(side, side), dtype=np.uint8)
    gray[:300, :300] = 255
    small = np.asarray(Image.fromarray(gray).resize((600, 900), Image.Resampling.LANCZOS),
                       dtype=np.uint8)
    crops = [{
        "id": "c1", "x": 0, "y": 0, "width": side, "height": side,
        "out_width": side, "out_height": side, "gray": gray,
    }, {
        "id": "c2", "x": 0, "y": 0, "width": side, "height": side,
        "out_width": 600, "out_height": 900, "gray": small,
    }]
    start = time.monotonic()
    result = recommend_title_position(
        crops, (0, 0, side, side), (8, 8), [], min_gray_diff=120,
    )
    elapsed = time.monotonic() - start
    assert result["found"] is True
    assert result["min_gray_diff"] >= 120
    x, y, w, h = result["title_box"]
    assert 0 <= x <= side - w and 0 <= y <= side - h and (w, h) == (8, 8)
    # 约 143 万候选、两张图、每色 8 档二分，向量化实现应在数秒内完成
    assert elapsed < 15.0, f"推荐耗时过长: {elapsed:.1f}s"
