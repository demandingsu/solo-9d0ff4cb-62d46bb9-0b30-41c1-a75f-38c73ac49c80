"""标题位推荐核心算法。

坐标约定（与其它模块一致）：
- 搜索区、标题框、主体框、裁图框均为**原图整数像素坐标**，左闭右开
  （框 (x, y, w, h) 覆盖像素列 x..x+w-1、行 y..y+h-1）。
- 标题框投到某张裁图 PNG 时，按该裁图横/纵方向各自的缩放比换算：
  横比 sx = out_width / crop.width，纵比 sy = out_height / crop.height；
  左上向下取整、右下向上取整，得到的像素区间同样不含右、下边界。
  取整用整数有理运算（整除 / 向上整除）实现，不引入浮点边界误差。
- 裁图 PNG 先按白底 alpha 合成，再用 Pillow 转灰度（L 模式），
  灰度差即像素亮度与黑(0)/白(255)字色的绝对差。

性能：搜索区/裁图最长边上限 1200，候选框最多约 1200x1200 个。
不逐个候选框重扫像素：对每个灰度差档位 D 只建一张二值违规掩膜的
二维积分图（prefix sum），任意矩形违规像素数 O(1) 向量化查询；
再对 D 二分（0..255 共 8 档）求出每个候选框可达的最大灰度差。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

# 字色灰度：黑字 0、白字 255
BLACK_GRAY = 0
WHITE_GRAY = 255


def _floor_div(a: int, b: int) -> int:
    """非负整数 a/b 向下取整。"""
    return a // b


def _ceil_div(a: int, b: int) -> int:
    """非负整数 a/b 向上取整。"""
    return (a + b - 1) // b


def project_title_box(title_box: tuple[int, int, int, int],
                      crop: dict) -> tuple[int, int, int, int]:
    """把原图标题框投影到一张裁图 PNG，返回 (px0, py0, px1, py1)（左闭右开）。

    crop 需含 x/y/width/height（原图裁框）与 out_width/out_height（PNG 尺寸）。
    调用方须保证标题框完整落在裁框内，因此所有分子均非负。
    """
    tx, ty, tw, th = title_box
    cw, ch = crop["width"], crop["height"]
    ow, oh = crop["out_width"], crop["out_height"]
    cx, cy = crop["x"], crop["y"]

    # 相对裁框原点的原图偏移 × 输出尺寸 / 裁框尺寸
    px0 = _floor_div((tx - cx) * ow, cw)
    px1 = _ceil_div((tx - cx + tw) * ow, cw)
    py0 = _floor_div((ty - cy) * oh, ch)
    py1 = _ceil_div((ty - cy + th) * oh, ch)
    return px0, py0, px1, py1


def load_crop_grayscale(path: Path) -> np.ndarray:
    """打开裁图 PNG：RGBA -> 白底合成 -> Pillow L 灰度，返回 uint8 二维数组。"""
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
    white_bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    composited = Image.alpha_composite(white_bg, rgba)
    gray = composited.convert("L")
    return np.asarray(gray, dtype=np.uint8)


def _integral(mask: np.ndarray) -> np.ndarray:
    """二值掩膜的二维积分图，形状 (H+1, W+1)，左上角带零边便于矩形查询。"""
    vals = mask.astype(np.int64)
    table = np.zeros((vals.shape[0] + 1, vals.shape[1] + 1), dtype=np.int64)
    sub = table[1:, 1:]
    np.cumsum(vals, axis=0, out=sub)
    np.cumsum(sub, axis=1, out=sub)
    return table


def _window_counts(table: np.ndarray,
                   x0: np.ndarray, y0: np.ndarray,
                   x1: np.ndarray, y1: np.ndarray) -> np.ndarray:
    """积分图上一次性查询全部候选框的矩形计数，结果形状 (len(y0), len(x0))。"""
    ix0 = x0[None, :]
    ix1 = x1[None, :]
    iy0 = y0[:, None]
    iy1 = y1[:, None]
    return table[iy1, ix1] - table[iy0, ix1] - table[iy1, ix0] + table[iy0, ix0]


def _projection_arrays(xs: np.ndarray, ys: np.ndarray,
                       title_w: int, title_h: int, crop: dict):
    """全部候选原点在一张裁图上的投影区间（向量化版 project_title_box）。"""
    cw, ch = crop["width"], crop["height"]
    ow, oh = crop["out_width"], crop["out_height"]
    cx, cy = crop["x"], crop["y"]

    px0 = ((xs - cx) * ow) // cw
    px1 = ((xs - cx + title_w) * ow + cw - 1) // cw
    py0 = ((ys - cy) * oh) // ch
    py1 = ((ys - cy + title_h) * oh + ch - 1) // ch
    return px0, py0, px1, py1


def recommend_title_position(crops: list[dict],
                             search_box: tuple[int, int, int, int],
                             title_size: tuple[int, int],
                             subject_boxes: list[tuple[int, int, int, int]],
                             min_gray_diff: int) -> dict | None:
    """计算共用标题位。

    crops: 每项含裁框/输出尺寸与已加载的灰度数组 ``gray``（uint8 二维）。
    成功返回 {"found": True, "title_box": (x,y,w,h), "text_color": "black"|"white",
             "min_gray_diff": int}；
    无解返回 {"found": False, "reason": "no_geometric_position"|"gray_diff_below_threshold",
             "best_diff": int}（best_diff 为不考虑门槛时可达的最大灰度差）。
    """
    sx0, sy0, sw, sh = search_box
    title_w, title_h = title_size

    # 候选标题框左上角：必须使整框落在搜索区内
    if sw < title_w or sh < title_h:
        return {"found": False, "reason": "no_geometric_position", "best_diff": 0}
    xs = np.arange(sx0, sx0 + sw - title_w + 1, dtype=np.int64)
    ys = np.arange(sy0, sy0 + sh - title_h + 1, dtype=np.int64)
    nx, ny = len(xs), len(ys)

    # 主体避让掩膜：标题框与任一主体框相交（正面积）即排除
    blocked = np.zeros((ny, nx), dtype=bool)
    for bx, by, bw, bh in subject_boxes:
        x_hit = (xs < bx + bw) & (xs + title_w > bx)
        y_hit = (ys < by + bh) & (ys + title_h > by)
        blocked |= y_hit[:, None] & x_hit[None, :]

    # 每张裁图预计算全部候选原点的投影区间；同时生成“标题框完整落入该裁框”掩膜
    projections = []
    for crop in crops:
        px0, py0, px1, py1 = _projection_arrays(xs, ys, title_w, title_h, crop)
        h, w = crop["gray"].shape
        inside_x = (xs >= crop["x"]) & (xs + title_w <= crop["x"] + crop["width"])
        inside_y = (ys >= crop["y"]) & (ys + title_h <= crop["y"] + crop["height"])
        inside = inside_y[:, None] & inside_x[None, :]
        blocked |= ~inside
        # 裁框外候选的投影可能为负，numpy 会把负索引当环形索引；
        # 这些候选已被 inside 屏蔽，这里把投影替换成合法零区间，保证索引安全
        px0 = np.where(inside_x, px0, 0)
        px1 = np.where(inside_x, px1, 0)
        py0 = np.where(inside_y, py0, 0)
        py1 = np.where(inside_y, py1, 0)
        # 防御性检查：对完整落入裁框的候选，投影必须落在 PNG 像素范围内
        if inside_x.any() and px1[inside_x].max() > w:
            raise ValueError("标题框横向投影超出裁图 PNG 范围")
        if inside_y.any() and py1[inside_y].max() > h:
            raise ValueError("标题框纵向投影超出裁图 PNG 范围")
        projections.append((crop["gray"], px0, py0, px1, py1))

    def feasible(diff: int, text_gray: int) -> np.ndarray:
        """返回 (ny,nx) 布尔掩膜：在所有裁图投影框内与字色灰度差均 >= diff。

        blocked 已合并主体避让与“未完整落入某张裁框”的候选，不可被循环覆盖。
        """
        ok = np.ones((ny, nx), dtype=bool)
        for gray, px0, py0, px1, py1 in projections:
            if text_gray == BLACK_GRAY:
                # 黑字：违规像素为灰度 < diff（即 |gray-0| < diff）
                violating = gray < diff
            else:
                # 白字：违规像素为灰度 > 255-diff（即 |255-gray| < diff）
                violating = gray > (WHITE_GRAY - diff)
            table = _integral(violating)
            counts = _window_counts(table, px0, py0, px1, py1)
            ok &= counts == 0
            if not ok.any():
                break
        return ok & ~blocked

    def best_for_color(text_gray: int) -> tuple[int, np.ndarray]:
        """二分该字色下可达的最大灰度差 D（D=0 恒可行），返回 (D, 可行掩膜)。"""
        lo, hi = 0, 255
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if feasible(mid, text_gray).any():
                lo = mid
            else:
                hi = mid - 1
        return lo, feasible(lo, text_gray)

    black_diff, black_ok = best_for_color(BLACK_GRAY)
    white_diff, white_ok = best_for_color(WHITE_GRAY)

    # 先按最低灰度差过滤，再取差值更大的字色；打平取黑字
    color_choices = []
    if black_diff >= min_gray_diff and black_ok.any():
        color_choices.append(("black", black_diff, black_ok))
    if white_diff >= min_gray_diff and white_ok.any():
        color_choices.append(("white", white_diff, white_ok))
    if not color_choices:
        # 区分：几何候选全被屏蔽（主体/裁框），还是灰度差达不到门槛
        geometric_feasible = (~blocked).any()
        if not geometric_feasible:
            return {"found": False, "reason": "no_geometric_position",
                    "best_diff": max(int(black_diff), int(white_diff))}
        return {"found": False, "reason": "gray_diff_below_threshold",
                "best_diff": max(int(black_diff), int(white_diff))}

    # 差值最大优先；同值黑字在前（black 先 append，排序稳定即可，这里显式给 key）
    color_choices.sort(key=lambda c: c[1], reverse=True)
    color, diff, ok_mask = color_choices[0]

    # 同档候选按最上、再最左选一个（row-major 第一个 True）
    flat_idx = int(np.argmax(ok_mask.reshape(-1)))
    iy, ix = divmod(flat_idx, nx)
    x, y = int(xs[ix]), int(ys[iy])
    return {
        "found": True,
        "title_box": (x, y, title_w, title_h),
        "text_color": color,
        "min_gray_diff": diff,
    }
