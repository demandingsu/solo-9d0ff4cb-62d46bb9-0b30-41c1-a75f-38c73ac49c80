"""端到端冒烟：对运行中的服务走完整业务流程并断言结果。

用法：python smoke_e2e.py BASE_URL PHOTO_PATH OUT_DIR
"""
import io
import sys
from pathlib import Path

import httpx
from PIL import Image

base, photo_path, out_dir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
out_dir.mkdir(parents=True, exist_ok=True)
c = httpx.Client(base_url=base, timeout=30)
ok = True


def check(name, cond, extra=""):
    global ok
    status = "PASS" if cond else "FAIL"
    if not cond:
        ok = False
    print(f"[{status}] {name} {extra}")


# 1. 上传
with open(photo_path, "rb") as fh:
    r = c.post("/images", files={"file": (photo_path.name, fh, "image/png")})
check("上传 PNG 返回 201", r.status_code == 201, str(r.status_code))
img = r.json()
iid = img["id"]
check("记录原图像素尺寸 160x90", (img["width"], img["height"]) == (160, 90), str((img["width"], img["height"])))

# 非 PNG 拒绝
r = c.post("/images", files={"file": ("x.txt", b"hello", "text/plain")})
check("非 PNG 上传被拒 400", r.status_code == 400, str(r.status_code))

# 2. 盖脸 A / 脸 B（不透明黑块），脸 C 暂不盖
r = c.post(f"/images/{iid}/occlusions", json={"x": 20, "y": 25, "width": 31, "height": 31, "color": "#000000"})
check("遮挡框 A 200", r.status_code == 200)
r = c.post(f"/images/{iid}/occlusions", json={"x": 75, "y": 25, "width": 31, "height": 31, "color": "#D2222D"})
check("遮挡框 B 200", r.status_code == 200)

# 3. 两张裁图：横幅（整图缩放）+ 缩略图（左侧局部，边缘切掉脸 A 的一部分 x=20..29）
r = c.post(f"/images/{iid}/crops", json={"x": 0, "y": 0, "width": 160, "height": 90,
                                         "out_width": 320, "out_height": 180})
check("横幅裁图 201", r.status_code == 201, r.text)
banner = r.json()["id"]

r = c.post(f"/images/{iid}/crops", json={"x": 10, "y": 15, "width": 40, "height": 60,
                                         "out_width": 80, "out_height": 120})
check("缩略图裁图 201", r.status_code == 201, r.text)
thumb = r.json()["id"]

# 下载并验证尺寸与不透明色块
r = c.get(f"/crops/{banner}/download")
check("横幅可下载 200", r.status_code == 200 and r.headers["content-type"] == "image/png")
banner_img = Image.open(io.BytesIO(r.content)).convert("RGBA")
check("横幅输出 320x180", banner_img.size == (320, 180), str(banner_img.size))
(out_dir / "banner.png").write_bytes(r.content)

r = c.get(f"/crops/{thumb}/download")
check("缩略图可下载 200", r.status_code == 200)
thumb_img = Image.open(io.BytesIO(r.content)).convert("RGBA")
check("缩略图输出 80x120", thumb_img.size == (80, 120), str(thumb_img.size))
# 裁切区域原图 x=10..49，遮挡块 A 从原图 x=20 起 => 缩略图内 x=(20-10)*2=20 起；
# 取遮挡块内部（避开缩放混色的边缘）验证不透明黑块
px = thumb_img.load()
check("边缘半张脸已被不透明黑块盖住",
      px[25, 25] == (0, 0, 0, 255) and px[45, 50] == (0, 0, 0, 255),
      str((px[25, 25], px[45, 50])))
check("遮挡块外仍是背景色", px[2, 2] == (180, 200, 220, 255), str(px[2, 2]))
(out_dir / "thumb.png").write_bytes(r.content)

# 4. 补画：盖住脸 C（x=130..159）。横幅裁入了这些原先没盖的像素 -> 停用；缩略图区域不含脸 C -> 保留
r = c.post(f"/images/{iid}/occlusions", json={"x": 130, "y": 25, "width": 30, "height": 31, "color": "#000000"})
body = r.json()
check("补画返回 200", r.status_code == 200)
check("仅横幅被标记停用", body["deactivated_crop_ids"] == [banner], str(body["deactivated_crop_ids"]))
check("新盖住像素数=30x31", body["newly_covered_pixels"] == 30 * 31, str(body["newly_covered_pixels"]))

r1 = c.get(f"/crops/{banner}/download")
r2 = c.get(f"/crops/{thumb}/download")
check("旧横幅链接 410 停用", r1.status_code == 410, str(r1.status_code))
check("410 响应带停用原因", r1.json()["detail"]["reason"] == "new_occlusion_uncovered_pixels")
check("缩略图链接照常 200", r2.status_code == 200, str(r2.status_code))

# 5. 再补一块完全落在旧遮挡 A 内部的框：没有新像素，任何链接都不受影响
r = c.post(f"/images/{iid}/occlusions", json={"x": 25, "y": 30, "width": 5, "height": 5})
check("重复覆盖无新像素", r.json()["newly_covered_pixels"] == 0 and r.json()["deactivated_crop_ids"] == [])
check("缩略图仍可下载", c.get(f"/crops/{thumb}/download").status_code == 200)

# 6. 重新出一张横幅，新图对齐当前全部遮挡框，链接可用且脸 C 位置已黑
r = c.post(f"/images/{iid}/crops", json={"x": 0, "y": 0, "width": 160, "height": 90,
                                         "out_width": 320, "out_height": 180})
new_banner = r.json()["id"]
r = c.get(f"/crops/{new_banner}/download")
check("新横幅 200", r.status_code == 200)
nb = Image.open(io.BytesIO(r.content)).convert("RGBA")
npx = nb.load()
# 原图脸 C 中心约 (145,40) -> 缩放 2x => (290,80) 应为黑色
check("新横幅脸 C 已涂黑", npx[290, 80] == (0, 0, 0, 255), str(npx[290, 80]))
# 脸 B 是红块 (90,40) -> (180,80)
check("新横幅脸 B 为红色遮挡", npx[180, 80] == (210, 34, 45, 255), str(npx[180, 80]))
(out_dir / "banner_v2.png").write_bytes(r.content)

# 7. 列表接口状态
listing = c.get(f"/images/{iid}/crops").json()
states = {x["id"]: x["active"] for x in listing}
check("裁图列表状态正确", states[banner] is False and states[thumb] is True and states[new_banner] is True,
      str(states))

# 8. 标题位推荐：在缩略图与新横幅上找共用标题位（搜索区取两裁框交集 x=10..49）
r = c.post(f"/images/{iid}/title-recommendations", json={
    "crop_ids": [thumb, new_banner],
    "search_box": {"x": 10, "y": 0, "width": 40, "height": 60},
    "title_width": 8, "title_height": 6,
    "subject_boxes": [{"x": 20, "y": 25, "width": 31, "height": 31}],  # 遮挡块 A 当主体避开
    "min_gray_diff": 100,
})
check("标题位推荐 200", r.status_code == 200, r.text)
rec = r.json()
check("推荐返回共用标题框与字色",
      rec["found"] is True and rec["text_color"] in ("black", "white")
      and rec["title_box"] is not None and rec["min_gray_diff_achieved"] >= 100,
      str(rec))
tb = rec["title_box"]
check("推荐框完整落在两张裁图与搜索区内",
      tb["x"] >= 10 and tb["y"] >= 0
      and tb["x"] + tb["width"] <= 50 and tb["y"] + tb["height"] <= 60,
      str(tb))
check("推荐框避开主体框",
      tb["x"] + tb["width"] <= 20 or tb["x"] >= 51
      or tb["y"] + tb["height"] <= 25 or tb["y"] >= 56,
      str(tb))

# 9. 停用后的裁图参与推荐 -> 409 且报出失效编号
r = c.post(f"/images/{iid}/title-recommendations", json={
    "crop_ids": [thumb, banner],  # banner 已在第 4 步停用
    "search_box": {"x": 10, "y": 0, "width": 40, "height": 60},
    "title_width": 8, "title_height": 6, "min_gray_diff": 100,
})
check("停用裁图参与推荐返回 409", r.status_code == 409, str(r.status_code))
check("409 报出失效编号", r.json()["detail"]["inactive_crop_ids"] == [banner],
      str(r.json()["detail"]))

print("\n", "全部通过" if ok else "存在失败项", sep="")
sys.exit(0 if ok else 1)
