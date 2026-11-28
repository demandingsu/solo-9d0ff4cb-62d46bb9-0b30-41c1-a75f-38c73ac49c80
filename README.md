# 活动合照遮挡裁图服务

FastAPI + Pillow + SQLite + NumPy。上传 PNG 活动合照，按**原图像素坐标**画不透明遮挡框盖住人脸，
再提交裁切框与输出尺寸，生成横幅 / 缩略图 PNG 下载链接。补画遮挡框后，受影响的旧裁图链接自动停用。
另提供**共用标题位推荐**：在 2~4 张同源裁图上找一处各版都能用的标题框与统一黑/白字色。

## 业务规则

1. **坐标全部基于原图像素**：遮挡框、裁切框的 `x/y/width/height` 都是原图坐标系，与输出尺寸无关。
2. **遮挡是不透明纯色块**：`ImageDraw.rectangle` 实心填充（alpha=255），颜色 `#RRGGBB`，缺省黑色。
3. **出图顺序固定**：先把当前全部遮挡框画到原图上 → 再按裁切框裁 → 再 LANCZOS 缩放到输出尺寸 → 存 PNG。
   因此**裁切边缘只留下一部分人脸（遮挡框比裁切框宽）时，框内像素在缩放前已被色块覆盖**，不会有原始像素泄漏。
4. **补画遮挡框的停用判定**：计算新框中「原先没被任何旧遮挡框盖住的像素」（掩膜相减）。
   - 某张 active 旧裁图的裁切区域只要与这些新像素有交集 → 下载链接停用，下载返回 `410 Gone`；
   - 与新像素不相交（完全没被新框碰到、或新框在它区域内只是重复盖旧像素）→ 照常 `200` 下载；
   - 停用记录写入 `crops.deactivated_at / deactivate_reason`，文件保留在磁盘但不再可下载。
5. **新裁图始终对齐当前全部遮挡框**：出图时实时重绘遮挡，不依赖历史裁图。
6. **共用标题位推荐**（`POST /images/{id}/title-recommendations`）：
   - 入参为 2~4 张**同源**裁图编号、原图上的搜索区、标题框宽高、要避开的主体框、最低灰度差（0~255）。
   - 标题框用**原图整数坐标**，必须落在搜索区内、完整落进每张裁图、且与任一主体框不相交。
   - 投影：用各裁图横、纵方向各自的缩放比（`out/crop`）把标题框投到裁图 PNG，
     左上**向下取整**、右下**向上取整**（整数有理运算，无浮点边界误差），像素区间不含右、下边界。
   - 裁图 PNG 先按**白底 alpha 合成**，再用 Pillow 转灰度（L，ITU-R 601 亮度）。
   - 所有版面共用同一字色（黑=0 或白=255）：取每个候选框在**全部投影框内**像素与字色的最小灰度差，
     返回满足最低灰度差且该差值最大的标题框原图坐标与字色（同档黑字优先、同位取最上最左）；无解返回 `found=false`。
   - 搜索区与参与计算的裁图 PNG 最长边均不得超过 1200 像素。
   - 性能：不逐个候选框重扫像素——每档灰度差只建一张二值违规掩膜的二维积分图，
     矩形违规计数 O(1) 向量化查询，再对灰度差 0~255 二分；1200 边、约 142 万候选实测约 2 秒。
   - 停用竞态：像素计算在写锁外执行，**不阻塞补画遮挡**；返回前在写锁内复查，
     所选裁图若在请求时或计算期间被停用，返回 `409` 并报出失效编号，请编辑更换裁图。

## 接口（详见 `/docs` Swagger UI）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/images` | multipart 上传 PNG（Pillow 校验真实格式），返回图片 id 与原图像素尺寸 |
| POST | `/images/{image_id}/occlusions` | 按原图像素补画一个遮挡框；返回新盖住像素数与本次停用的裁图 id 列表 |
| GET  | `/images/{image_id}/occlusions` | 查看当前全部遮挡框 |
| POST | `/images/{image_id}/crops` | 提交裁切框 + `out_width/out_height`，生成 PNG，返回下载链接 |
| GET  | `/images/{image_id}/crops` | 该图全部裁图（含已停用状态） |
| GET  | `/crops/{crop_id}` | 单张裁图元数据与状态 |
| GET  | `/crops/{crop_id}/download` | 下载 PNG；已停用返回 `410`，body 含停用时间与原因 |
| POST | `/images/{image_id}/title-recommendations` | 2~4 张同源裁图上推荐共用标题框与黑/白字色；裁图停用返回 `409` |
| GET  | `/health` | 健康检查（compose healthcheck 用） |

### 典型流程（`/docs` 里可直接试）

1. `POST /images` 传 PNG，记下返回的 `id`；
2. `POST /images/{id}/occlusions` 填人脸框原图像素坐标（可反复补画）；
3. `POST /images/{id}/crops` 填裁切框与输出尺寸，拿 `download_url`；
4. `GET /crops/{crop_id}/download` 下载；补画遮挡后再下载受影响的旧链接会得到 `410`。

## Docker Compose 运行

```bash
docker compose up --build
# 打开 http://localhost:8000/docs
```

SQLite 库、原图、裁图都放在命名卷 `crop-data`（容器内 `/data`，可用环境变量 `APP_DATA_DIR` 改）。

## 本地开发运行（无 Docker 时）

```bash
python3 -m venv --without-pip .venv        # 本机若没有 pip，可先用 get-pip.py 装进 venv
.venv/bin/pip install -r requirements-dev.txt
APP_DATA_DIR=./data .venv/bin/uvicorn app.main:app --reload
```

## 数据模型（SQLite，WAL 模式）

- `images(id, filename, width, height, created_at)`
- `occlusions(id, image_id, x, y, width, height, color, created_at)`
- `crops(id, image_id, 裁切框4字段, out_width, out_height, file_path, active, deactivated_at, deactivate_reason, created_at)`

写操作（补遮挡 + 停用旧裁图、出图 + 登记）在进程内写锁下走单事务，保证原子性；
每个请求一条 SQLite 连接（`check_same_thread=False`，适配 FastAPI 同步路由线程池）。

## 自测

```bash
.venv/bin/python -m pytest tests/ -q
```

- `tests/test_upload_validation.py`：PNG 校验、伪装 content-type 拒绝、框越界 / 颜色非法 / 404。
- `tests/test_crop_pipeline.py`：输出尺寸、不透明色块、**裁切边缘半张脸先盖后缩**、框外遮挡不串图、多框叠加。
- `tests/test_occlusion_lifecycle.py`：补画只停用受影响裁图、重复覆盖旧像素不停用、部分重叠仅新像素触发、
  边缘相交停用、`410` 响应体、停用后重出图可用、列表状态。
- `tests/test_title_recommendation.py`：投影 floor/ceil 与横纵独立缩放、白底合成与 Pillow 灰度、
  黑/白字选择与最低灰度差达标/无解、搜索区/完整落入/主体避让/整数坐标、请求时与计算期间停用 `409`、
  写锁不阻塞补遮挡、入参校验（数量/重复/同源/404/1200 上限）、1200 边性能；另用暴力参照做随机交叉验证。
- `tests/manual/`：生成模拟合照的脚本与对运行中服务的端到端冒烟脚本（httpx + 像素断言 + 图片目检，含推荐与 409）。

## 已知边界 / 未完成项

- 运行环境未安装 Docker，**compose 配置只做了 YAML 与 Dockerfile 静态核对，未实际 `docker compose up` 验证**；
  容器外已用 uvicorn 完整跑通同一应用与同一数据目录布局（`/data` 等价路径），推荐接口也在该进程上做了 HTTP 端到端验证。
- 未做用户鉴权 / 多租户隔离，下载链接是可猜测的随机 id（知道 id 即可下载）。
- 未限制上传文件大小与并发数；超大图依赖 `MAX_OUTPUT_DIM`（单边 10000px）兜底输出尺寸；
  标题位推荐另受 `MAX_RECOMMEND_DIM`（搜索区与裁图 PNG 最长边 1200px）约束。
- 遮挡框只支持矩形纯色块，不支持多边形 / 马赛克 / 模糊。
- 停用的裁图文件不会自动删除（保留审计痕迹），也没有垃圾回收与分页接口。
- 标题位推荐只比较像素灰度差，不做文字排版/字号自适应；字色仅黑、白两档，不支持其它颜色。
- 推荐为只读计算，不落库；每次请求重新加载裁图 PNG 并重建积分图，未做结果缓存。
