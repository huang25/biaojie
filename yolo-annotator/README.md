# 标界 · 内网图片标注平台

## 2.0.0 当前版本

当前版本增加多套天翼云存储、项目存储授权、YOLO26n 批量在线训练、
训练指标与日志、CPU ONNX 导出和成果下载。PG、Redis、应用分别独立部署，
应用 Compose 不包含数据库；内网使用 HTTP，本地持久磁盘代替 PVC。

部署入口在同级目录 [biaojie-v2-deploy](../biaojie-v2-deploy/README.md)，
完整中文操作说明见 [部署、迁移与验收](../biaojie-v2-deploy/docs/OPERATIONS.zh-CN.md)。
使用其中的 Compose、环境模板、独立备份脚本和离线镜像工具。
不得使用下方历史版本的 TLS、KubeSphere 或镜像标签作为 V2 部署配置。

训练必须提前准备本地 `yolo26n.pt`，并在实际 910B2 上完成逐卡训练与 ONNX
验证。默认 `TRAINING_ENABLED=false`，没有兼容环境或权重时明确报错。
训练代码不会退回 CPU 训练。CPU 仅负责训练后的 ONNX 转换。

多存储凭据使用 Fernet 加密，主密钥通过独立文件只读挂载并单独备份。
管理员创建及授权存储，项目负责人选择默认值；上传、云端导入及训练均可指定存储。
历史图片和任务保留原 `storage_id`，不随默认值改变。

开发验证命令：

```sh
cd backend
../.venv/bin/python -m pytest -q
cd ../frontend
npm ci
npm test
npm run build
```

`TEST_DATABASE_URL` 可指向专用测试 PostgreSQL，测试会创建及删除临时 schema。
`STORAGE_MIGRATION_DATABASE_URL` 单独启用真实 PG 迁移测试。请勿使用生产数据库。
端到端测试见 `frontend/e2e/v2.spec.ts` 与 `v2-real.spec.ts`。
实际环境限制和交付证据见 V2 部署目录的交付记录。

## V1 历史文档

以下保留为历史部署与验证参考，其中的脚本、配置和镜像不属于 V2 部署包。

中文图片库与矩形框标注工作台。支持本地图片/文件夹上传、天翼云已有图片导入、项目成员管理、标注自动保存、编辑锁、失败重试及 YOLO 数据集导出。

## 本地启动

需要 Python 3.11+、Node.js 22.12+。在项目目录运行：

```bash
bash scripts/dev.sh
```

访问 `http://127.0.0.1:5173`。开发账号为 `admin`，开发密码为 `Annotate2026!`。可通过 `DEV_ADMIN_USERNAME`、`DEV_ADMIN_PASSWORD` 设置首次创建的管理员。已有账号不会因修改环境变量而被重置。

本地模式明确使用 SQLite、本地文件存储和同步后台任务；文件位于 `var/`。这是方便体验的开发环境，生产环境使用下面的配置。端口 8000、5173 必须空闲；退出脚本时同时停止两个服务。

## 内网部署

需要一台可访问天翼云对象存储的 Linux 服务器、Docker Engine 与 Docker Compose。建议起步配置为 4 核 CPU、8 GB 内存；暂存磁盘须容纳上传队列与整个导出 ZIP 的空间。

1. 将 `.env.example` 复制为 `.env`，填写环境中已有的 PostgreSQL、Redis 连接信息、管理员密码（至少 12 字符）以及真实的天翼云 S3 接口参数。
2. 将内网域名的 TLS 证书与私钥分别放到 `deploy/certs/fullchain.pem` 和 `deploy/certs/privkey.pem`。`PUBLIC_ORIGIN` 必须与用户实际访问的 HTTPS 地址及端口一致。
3. 启动服务：

```bash
docker compose config --quiet
docker load -i ../biaojie-images-linux-amd64.tar.gz
docker compose up -d --no-build --pull never
docker compose ps
```

默认 Compose 部署访问 `https://annotator.internal:8443`；在内网 DNS 配置该域名，或改为实际域名。该配置使用受客户端信任的内网证书，登录 Cookie 仅经 HTTPS 传输。

用户指定的 KubeSphere 内网 HTTP 部署另用 `deploy/Dockerfile.web-http` 构建 Web 镜像，监听 80 端口并代理到 `biaojie-backend.p25hnhnyf0002:8000`。后端 `1.0.2-20261103` 起允许在 `APP_ENV=production` 下显式设置 `SESSION_COOKIE_SECURE=false`，PG、S3、Celery 仍为必需。默认 Cookie 设置仍为 Secure；HTTP 部署须同步修改该环境变量。KubeSphere 操作说明在部署目录的 `kubesphere/README.md`。

`.env` 中包含 `$`、`#` 的密码或密钥应使用单引号包裹，保留原始字符。应用通过独立的数据库主机、账号和密码配置构造连接地址，密码无需手工进行 URL 编码。

服务仅包括 `web`、`api`、`worker`、`beat`，使用两个应用镜像；API、worker 和 beat 共用后端镜像及 `appdata` 持久卷。仅 Web 端口对外开放。Compose 不创建、管理或删除 PostgreSQL、Redis。不要在常规停机时使用 `docker compose down -v`。

### 已有 PostgreSQL、Redis

| 参数 | 用途 |
| --- | --- |
| `POSTGRES_HOST` / `POSTGRES_PORT` | 容器可访问的现有 PG 地址和端口，默认端口 5432 |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | 专用数据库、账号和密码 |
| `POSTGRES_SCHEMA` | 平台专用 schema，默认 `public`；使用小写字母、数字和下划线，不能以数字开头 |
| `REDIS_URL` | 现有 Redis 连接 URL，包括认证和专用逻辑库编号 |
| `IMAGE_REGISTRY` | 可选的仓库前缀，包含结尾 `/`；留空使用本地镜像 |
| `IMAGE_TAG` | 镜像标签，默认 `1.0.1-20261103` |
| `IMAGE_PLATFORM` | 镜像架构，默认 `linux/amd64` |

提前创建目标数据库及平台专用 schema，并授予应用账号连接、schema USAGE 和 CREATE 权限。首次启动由 API 在 `POSTGRES_SCHEMA` 中初始化表。结构化 PG 配置会在每个连接的启动参数中设置 `search_path`，不回退到其他业务 schema；直接配置 `DATABASE_URL` 时保留其显式连接参数。PG 和 Redis 的持久化、备份与可用性沿用环境现有运维方式。

Redis 必须为平台分配独立逻辑库，避免与其他 Celery 应用共用队列，例如 `redis://:encoded-password@redis.internal:6379/5`；URL 中密码的特殊字符需要进行百分号编码。有 Redis ACL 用户时使用 `redis://username:encoded-password@redis.internal:6379/5`。不支持独立逻辑库的实例应分配平台专用实例。

容器中的 `127.0.0.1` 指向容器本身。填写容器可路由的服务器内网地址，放通应用宿主机到 PG、Redis 和天翼云 Endpoint 的网络访问。启动失败时查看 `docker compose logs api worker`，核对数据库权限、连接认证与网络。

### 天翼云对象存储

`.env` 中配置：

| 参数 | 用途 |
| --- | --- |
| `S3_ENDPOINT_URL` | 实际区域的 S3 兼容接口地址，包含协议 |
| `S3_BUCKET` | 图片所在的私有桶 |
| `S3_REGION` | 该接口要求的签名区域 |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | 服务端访问凭据 |
| `CLOUD_PREFIX` | 允许用户导入的目录前缀 |

当前适配器采用 S3 v4 签名和 path-style 地址，并使用不带可选 `aws-chunked` 校验尾部的上传格式，以兼容天翼云 ZOS。实际 Endpoint、签名区域和权限需要用部署账号验证。浏览器始终通过 API 访问图片，无需开放桶的公网读取或配置浏览器跨域。

建议使用专用数据桶。账号需要上传管理目录、读取图片、列出允许导入的前缀；导入云端图片时不会修改或删除源对象。检查脚本需要对自身创建的测试对象执行读、写、列举、删除：

```bash
docker compose exec -T api python - < scripts/check_storage.py
```

脚本只删除自己创建的检查对象。AK/SK 不进入浏览器、前端打包产物或日志。未提供真实凭据前，不能把本地兼容接口测试视为实际天翼云验收。

### 离线环境

前端不依赖在线字体或外部图片服务。接口文档为 `/api/docs`，接口定义为 `/api/openapi.json`，文档资源随服务提供。

交付镜像包为 `biaojie-images-linux-amd64.tar.gz`，包含 `biaojie-backend:1.0.1-20261103` 和 `biaojie-web:1.0.1-20261103`，不包含 PG、Redis 或部署密钥。使用离线镜像时将 `.env` 的 `IMAGE_REGISTRY` 留空；使用远端仓库时填写仓库前缀并执行 `docker compose pull`。从源码重新构建时，在有网且已安装 Docker Buildx 的环境执行：

```bash
bash scripts/build-images.sh
# ARM64 Linux 服务器需重新构建，并在 .env 设置 IMAGE_PLATFORM=linux/arm64
IMAGE_PLATFORM=linux/arm64 bash scripts/build-images.sh
```

脚本无需部署 `.env`，默认生成项目上级目录中的镜像压缩包和 `.sha256` 校验文件。可用 `IMAGE_TAG` 指定版本，第一个参数可指定压缩包路径；部署配置必须使用相同标签和架构。后端 Docker 上下文、前端构建上下文均排除 `.env`、本地数据和私钥。

将镜像压缩包及部署配置包迁入内网并在同一目录解压部署包。进入解压后的 `biaojie-deploy` 目录，配置 `.env` 和证书，再运行上面的导入、启动命令。Python 和 npm 依赖下载只发生在构建阶段，启动时无须拉取镜像。部署包可直接启动，重新构建则使用源码包。

## 使用流程

1. 管理员在“账号管理”创建团队账号。
2. 创建项目，在“项目设置”添加类别和成员。
3. 在“图片库”上传图片/文件夹，或按存储桶前缀导入；“任务记录”显示进度与失败明细。
4. 打开图片，绘制矩形框并设置类别。支持选择、移动、缩放、删除、撤销/重做、画布缩放和平移。
5. 自动保存只保存草稿；点击“完成标注”才纳入导出。无目标图片需要再次明确确认。
6. 创建导出任务，选择训练集比例和随机种子，在任务记录下载 ZIP。

单图最大 50 MiB，支持 JPEG、PNG、WebP；图片最大 6000 万像素。前端每批最多提交三张图片，后台逐张处理。类别编号从 0 开始且不复用；已被引用的类别不能删除，可停用。停用类别仍保留在导出的类别映射里。

图片编辑租约为 90 秒，工作台每 25 秒续期；同一账号的两个标签页也互斥。断网或失去编辑权时停止写入并保留本机草稿。旧版本草稿可下载为 JSON，确认保留后再加载服务器版本。请在原浏览器与原账号下恢复本机草稿。

云端对象记录 ETag 与版本；源文件发生变化后，预览、标注和导出会阻止继续使用。负责人确认后可在工作台重新导入图片，原有框会清空。该操作不会修改云端源文件。

### 导出格式

```text
data.yaml
images/train/image_00000001.jpg
images/val/image_00000002.jpg
labels/train/image_00000001.txt
labels/val/image_00000002.txt
```

每行标签为 `class_id x_center y_center width height`，坐标归一化到 0–1，保留八位小数。图片方向在预览、标注和导出中一致，统一导出为 JPEG；无目标图片对应空 `.txt` 文件。文件名使用图片 ID，避免重名覆盖。

默认 80%/20% 划分；小样本会按整数取整，训练与验证至少各有图片才能进行常规训练。相同图片集合、比例与种子生成相同划分。导出任务固定创建时的图片清单、类别和标注版本；后续修改不进入已创建任务。失败任务不提供部分 ZIP，重试仍使用同一份快照。

导出文件有效期 24 小时。Celery beat 每分钟清理过期文件；中断或超时任务会标记失败，允许手动重试。

训练环境解压 ZIP 后可使用：

```bash
yolo detect train data=/absolute/path/to/data.yaml model=yolo11n.pt epochs=100 imgsz=640
```

首次使用预训练模型通常需要先在有网环境取得模型文件，再迁入训练环境。训练服务不属于本平台。

## 验证与维护

```bash
cd backend
../.venv/bin/python -m pytest tests -q
cd ../frontend
npm ci
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

浏览器测试要求开发服务正在运行，默认使用开发账号，可通过 `E2E_USERNAME` 和 `E2E_PASSWORD` 覆盖。测试会创建带“验收项目”前缀的项目和少量测试图片。

可选安装 `ultralytics` 后，使用 `scripts/verify_yolo.py` 检查导出并执行 1 轮 CPU 训练冒烟验证：

```bash
.venv/bin/pip install ultralytics==8.4.194
.venv/bin/python scripts/verify_yolo.py validation/smoke-dataset.zip --train --output var/yolo-validation
```

验证样本为 4 张合成图片，仅用于格式和训练链路检查。验证脚本从 YAML 初始化模型，不下载预训练权重；Ultralytics 首次处理中文类别时可能下载 Unicode 字体，应在有网环境预热依赖和字体缓存后再迁入离线训练环境。平台本身不依赖该验证工具或外部字体。验证结果见 `VALIDATION.md`。

数据库备份、恢复：

```bash
# 在安装了 PostgreSQL 客户端的应用部署主机执行。
# 使用部署 .env 中对应的实际连接值；脚本不加载 .env。
export PGHOST=pg.internal PGPORT=5432 PGUSER=annotator PGDATABASE=annotator
export PGSCHEMA=annotate # 必须与部署 POSTGRES_SCHEMA 一致；省略时仅备份/恢复 public
# 通过 PGPASSFILE（权限 0600）提供密码，或在安全环境中设置 PGPASSWORD。
export PGPASSFILE=/secure/annotator.pgpass
bash scripts/backup.sh /secure/backup-directory
bash scripts/restore.sh /secure/backup-directory/database-YYYYMMDD-HHMMSS.dump
```

客户端版本应不低于 PG 服务端主版本。备份只包含 `PGDATABASE` 中 `PGSCHEMA` 指定的 schema，恢复也仅选择该 schema。备份可从能连接 PG 的运维主机执行，恢复必须在应用部署主机或已配置相应 Docker context 的运维主机执行，确保 Compose 操作的是目标应用。恢复脚本先检查备份，停止四个应用服务，再在单个事务内恢复 schema 并重新启动应用；失败时保留应用停止状态供排查。恢复会替换目标 schema 中的平台数据，运行前核对连接目标并保留当前备份。

恢复期间由环境管理员确保没有其他应用实例写入该库。脚本不启动、停止或清空现有 PG、Redis。请同时安全备份 `.env` 和证书；原图位于对象存储，应单独启用适合业务的备份或版本策略。未完成的暂存上传和导出 ZIP 不属于长期备份数据，可以重新导入/导出。

日志与健康检查：

```bash
docker compose logs --tail=100 api worker beat
curl --cacert /path/to/internal-ca.pem https://annotator.internal:8443/api/health
```

健康接口报告 API 与运行模式，不代表实际桶权限已经验收。首次安装自动创建数据库结构；后续变更表结构应先备份并执行版本对应迁移，不能仅依赖 `create_all` 升级已有库。
