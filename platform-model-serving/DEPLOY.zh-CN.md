# 昇腾 910B 模型服务增量部署

目标项目：`/data/biaojie/biaojie-compose`，已有 `compose.training.yaml`、`.env.training`、Linux ARM64 与训练卡 0/1。升级沿用原部署、数据库、Redis、数据目录及驱动，不改宿主机 Docker 配置。应用层升级会重建 API、Web、Celery、卡 0 训练和 CPU 导出容器；卡 1 的训练容器停止并移除，由推理 worker 独占。旧镜像、原 Compose、配置和历史数据全部保留。

要求 Docker Compose 支持 `!override`、`!reset`（v2.24.4 或以上）和 `up --wait`。只对允许的内网开放新增地址 `${HTTP_BIND_IP}:28081`，禁止公网直连；HTTP 不加密，应在受控内网使用，如跨信任边界需单独部署 TLS。PostgreSQL、Redis 保持原容器、端口、镜像及卷。不要启用 `reserved-card-1` 或使用旧启动脚本启动全套训练服务。

## 打包与建镜像

`2.1.1` 修复旧版构建可能把仅 root 可读的文件复制到应用镜像的问题。使用本包中的完整脚本及 Compose 覆盖文件，不混用 `2.1.0` 或旧预检补丁。原部署目录及旧镜像保持不变。

增量包已包含 `backend/app/`、`frontend/dist/`、前端源代码和升级脚本，不包含 Docker 镜像、`.env*`、运行数据或私钥。先校验归档，再解包到目标机的独立目录，不覆盖原 Compose 部署目录：

```bash
sha256sum -c platform-model-serving-2.1.1.tar.gz.sha256
tar -xzf platform-model-serving-2.1.1.tar.gz
cd platform-model-serving-2.1.1
```

使用增量包时无需构建前端。只有修改前端源码后，才需要在有 npm 缓存或可联网的构建机重新生成 `dist/`：

```bash
cd frontend
npm ci --no-audit --no-fund
npm run build
```

在存有原已验证镜像的 Linux ARM64 Docker 主机执行。可在目标机本地构建，也可在同构构建机构建后传输；以下命令不启动容器，不下载依赖：

```bash
sudo bash build-images.sh ./backend/app ./frontend/dist
```

生成 `biaojie-api:2.1.1-serving`、`biaojie-web:2.1.1-serving`、`platform-inference-worker:2.1.1-910b`。推理 worker、卡 0 训练和 CPU 导出共用第三个镜像；其 CANN、Torch、运行入口和镜像中已验证的 `training_runner.py` 不被覆写。API 与 gateway 共用第一个镜像，Web 保留原 Nginx 配置。脚本只对临时构建目录中的代码和静态资源统一权限，不修改原文件、持久目录或密钥权限，也不会覆盖已存在的发布标签。如 BuildKit 找不到本地基础镜像，改在支持本地镜像库的 Docker builder 上构建；不应拉取同名镜像或更改目标机 Docker。

若在同构构建机生成镜像，用现有离线流程传输：

```bash
docker save -o platform-model-serving-images.tar \
  biaojie-api:2.1.1-serving biaojie-web:2.1.1-serving platform-inference-worker:2.1.1-910b
sha256sum platform-model-serving-images.tar > platform-model-serving-images.tar.sha256
# 目标机先校验并确认三个发布标签尚未存在
sha256sum -c platform-model-serving-images.tar.sha256
docker load -i platform-model-serving-images.tar
```

## 原地升级

1. 安排维护窗口，阻止新任务提交，包括 UI、内部脚本及直连 API。等待导入/预标注、排队训练、两卡运行、CPU 导出全部结束；从 `npu-smi info` 核对卡 1 上没有其他容器或宿主机进程。确认 `${HTTP_BIND_IP}:28081` 未被监听；检查旧镜像仍在，不要清理。
2. 按现有运维流程取得 PostgreSQL 备份并检查可恢复性。可记录升级前 `postgres`、`redis` 的容器 ID 和关键数据统计，验收时比较，不要分享包含凭据的原始 Compose 配置。
3. 在此目录先运行 `check`，成功后才运行 `up`。二者都先用临时容器以非 root 用户验证 Python 导入；推理 worker 探针保留镜像原有 Ascend 启动入口，并沿用 Compose 配置的用户及附加组。此步骤不联网，不挂载数据库配置、数据或 NPU。`check` 随后用旧版 API 镜像查询队列，不会停止或重建现有服务。排空检查发现未结束的训练、导出或卡 1 保留占用就拒绝继续，不能跳过。

```bash
sudo python3 deploy.py check
sudo python3 deploy.py up --maintenance-confirmed
```

若收到 `Non-root import check failed`，停止升级。按失败的镜像运行对应命令查看具体导入错误；两条命令均不读取线上配置或连接数据库。推理 worker 示例如下使用原部署的附加组 `100`、`1000`。

```bash
sudo docker run --rm --pull=never --runtime=runc --network=none \
  --entrypoint python biaojie-api:2.1.1-serving \
  -c "import os; assert os.geteuid() == 10001; import app.main, app.migrate, app.inference_gateway"

sudo docker run --rm --pull=never --runtime=runc --network=none \
  --user 10001:10001 --group-add 100 --group-add 1000 \
  platform-inference-worker:2.1.1-910b python -u \
  -c "import os; print('uid:', os.geteuid(), 'groups:', os.getgroups()); assert os.geteuid() == 10001; import app.inference_worker, app.training_runner; print('IMPORT_OK')"
```

脚本通过新版 API 镜像执行 `python -m app.migrate --inference-only`，只执行新增的推理数据库迁移。它再次检查任务、停止并移除 `trainer-1`，再逐组启动显式列出的服务。所有更新及迁移均用 `--no-deps`；不要使用 `docker compose down`、`up`（不带受控服务列表）、`--remove-orphans` 或删除卷等替代命令。

4. 保持维护状态，核对 Compose 健康以及实机验收。网关 HTTP 健康和 worker 心跳只证明进程运行，不证明模型已在 NPU 上完成推理。

## 目标机验收

在本机和授权的内网客户端分别验证，记录时间、退出状态、NPU 卡号和测试模型版本，不保留 Token 或真实图片内容。

- `curl -fsS "http://<内网IP>:28081/v1/health"`，确认返回成功；已存在 Web 地址可登录、查看历史项目/训练记录。对比 PostgreSQL、Redis 容器 ID 与升级前一致。
- 模型服务页查看项目模型，选择一次完成训练的权重作为推理服务；验证无管理权限用户不能启用、停用或管理 API 凭证。API 密钥只从安全终端或保管工具读取。
- 校验无密钥/错误密钥失败，项目 A 的密钥不能访问项目 B。测试 `/v1/projects/<项目ID>/infer` 上传单图和 JSON `image_url`，以及 `/v1/projects/<项目ID>/infer-jobs` 上传多图和 JSON `image_urls`。验证响应结构、批量顺序与每张图坐标；同时测试非法输入、单张损坏、受阻 URL、撤销密钥后的请求。
- 运行 `npu-smi info`：卡 1 由推理 worker 使用；在卡 0 启动一项受控训练，卡 1 同时完成真实目标检测。验证旧训练入口仍能完成并产出 ONNX 等导出文件，平台训练卡列表只有 `0`。推理不能降级到 CPU，不能以健康探针代替实机验证。
- 检查只有旧 Web 端口和新内网推理端口，无容器发布 PostgreSQL/Redis 或 worker 端口。恢复流量前确认所有验收项通过。

单图响应为 `width`、`height`、`model_version_id` 和 `detections`。每个检测项返回 `class_id`、`class_name`、`confidence`、像素坐标 `x1/y1/x2/y2` 和同字段的 `normalized` 坐标。单图最多等 30 秒，未完成时与批量提交一样返回 `202` 和 `job_id`。批量结果 ZIP 包含 `results.jsonl`、`index.json`、`failures.json`；输入和结果自任务完成后保留 24 小时。URL 域名必须精确匹配，非公网地址须通过 CIDR 明确授权，回环、链路本地和元数据地址不可授权。

示例（`read -s` 和 curl 配置标准输入避免把密钥放入命令历史或进程参数；不要开 `set -x`）：

```bash
origin=http://10.20.30.40:28081  # 替换为目标内网地址
project=42                      # 替换为测试项目 ID
read -rs -p 'X-API-Key: ' model_key; printf '\n'
model_curl() { printf 'header = "X-API-Key: %s"\n' "$model_key" | curl --config - "$@"; }
model_curl -fsS -F 'image=@smoke.jpg' "$origin/v1/projects/$project/infer"
model_curl -fsS -F 'images=@smoke.jpg' -F 'images=@smoke2.jpg' \
  "$origin/v1/projects/$project/infer-jobs"
# 从 202 响应取得 job_id，查询状态；完成后读取结果
job_id='<返回的 job_id>'
model_curl -fsS "$origin/v1/infer-jobs/$job_id"
model_curl -fsS "$origin/v1/infer-jobs/$job_id/result"
unset model_key
```

## 回滚

先阻止新增 Web 和推理请求，等现有任务（含推理和两类训练/导出）结束。保留目标机现有 `.env.training`、`compose.training.yaml` 及全部旧镜像，然后执行：

```bash
sudo python3 deploy.py rollback --maintenance-confirmed
```

回滚先停止并移除推理网关及 worker，才会恢复旧版 API、Web、Celery、CPU 导出和两卡训练。核对 `28081` 已关闭、旧 Web 正常、训练可见设备恢复 `0,1`、数据库/Redis 容器未重建。新增推理表、推理历史和模型文件保留，旧软件不会使用新增表；回滚不执行删表或整库恢复，以免重置升级期间产生的业务数据。
