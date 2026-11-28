"""生成端到端测试用的模拟合照（纯色背景 + 几个彩色圆代表人脸）。"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

out = Path(sys.argv[1])
img = Image.new("RGBA", (160, 90), (180, 200, 220, 255))  # 横幅 16:9
draw = ImageDraw.Draw(img)
# 三个“人脸”圆，位置刻意一个贴着右边缘（模拟裁切后只剩半张脸）
draw.ellipse([20, 25, 50, 55], fill=(255, 220, 170, 255))   # 脸 A 圆心 35,40
draw.ellipse([75, 25, 105, 55], fill=(255, 220, 170, 255))  # 脸 B 圆心 90,40
draw.ellipse([130, 25, 160, 55], fill=(255, 220, 170, 255)) # 脸 C 贴右边 x=130..159
img.save(out, format="PNG")
print(out, img.size)
