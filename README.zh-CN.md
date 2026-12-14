# 标界平台移交说明

整理日期：2026 年 12 月 7 日。适用于接手现有内网平台，或在兼容的 Linux ARM64 / 昇腾 910B2 服务器上重建。

## 交付清单

- `biaojie-handoff-core.tar.gz`：前后端源码、测试和依赖清单，基础 Compose 配置、训练接入包、模型服务 2.1.1 增量包及其 worker 预检补丁，以及部署与回滚文档。
- `offline/`：基础 Compose（含 PostgreSQL、Redis、应用镜像和公开预训练权重）、910B 训练基础镜像与样例，以及重建宿主机时可参考的 ARM64 Docker/Compose 安装介质。接手原服务器不需要重复传输或加载这些大文件。
- `SHA256SUMS`：交付件校验清单。传输后在本目录运行 `sha256sum -c SHA256SUMS`（macOS 可用 `shasum -a 256 -c SHA256SUMS`）。

未包含现场 `.env`、`.env.training`、数据库和 Redis 备份、Fernet 主密钥、对象存储凭据、API Key、业务图片或训练产物。现场配置、可恢复的备份和主密钥应通过单位批准的渠道单独交接，不通过聊天发送。

## 接手现有服务器

1. 解开主包：`tar -xzf biaojie-handoff-core.tar.gz`。先看 `biaojie-handoff-core/platform-model-serving/DEPLOY.zh-CN.md`，再以现场 Compose 标签和容器状态核对部署目录（上次为 `/data/biaojie/biaojie-compose`）。不要把源码目录里的历史 Compose 当作当前线上配置。
2. 当前部署设计为物理 NPU 0 训练、物理 NPU 1 推理，卡 1 在容器内为 `npu:0`。Web 使用现有内网绑定，推理使用 `28081`。继续使用现场 PG、Redis、盘符和驱动；接手时不执行全栈 `down`、不重建中间件、不重跑磁盘初始化。
3. 已收到基础平台验收通过、两张卡分别完成 YOLO26n 单轮训练及 ONNX 一致性验证、模型服务升级脚本启动成功的记录。**尚无卡 1 对真实图片返回检测结果的验收记录。** 在受控内网用已发布模型先验证本地 JPEG 的 multipart `image=@文件`；`200` 且返回检测 JSON 才算调用成功，`202` 需要继续查任务。
4. URL 推理排障：已测对象的 GET 返回 `200`、`application/octet-stream`，而 worker 要求 `image/*`；本地上传复测停在 `curl (26)`，未验证 NPU。核对精确域名策略，在对象存储侧纠正真实图片类型或在重新签名时指定正确响应类型；不要放松 URL 安全策略，也不要把已签名链接直接拼接参数。

## 在新机恢复

1. 核对 ARM64、910B2、驱动、CANN 和 Docker/Compose 兼容性。基础平台按 `deployments/biaojie-compose-2.0.0-config.tar.gz` 内的 `README.zh-CN.md` 与 `offline/` 中的完整离线包恢复，配套镜像 ID 校验补丁在 `deployments/`。现有部署无需重装 Docker；附带安装介质不是可跨主机套用的磁盘或系统升级脚本。
2. 从 `ascend-training-910b-20261108-offline.tar` 加载 910B 基础镜像。训练接入按 `deployments/ascend-compose-training-20261108.tar.gz` 的说明执行；新主机要用配套验收补丁取得本机真实逐卡报告，不能将旧机结果当作新机验收。先固化正式训练镜像 `platform-trainer:2.0.1-910b`。
3. 解开 `platform-model-serving-2.1.1.tar.gz`，使用同目录 `platform-model-serving-2.1.1-worker-preflight-fix.tar.gz` 中的 `deploy.py`、`compose.inference.yaml` 和 `DEPLOY.zh-CN.md` 覆盖解开的 **升级工作目录** 中的同名文件，不覆盖原应用部署目录。主包中 `platform-model-serving/` 提供已包含预检修复的脚本供查阅。按修复后的文档，从已加载的 ARM64 基础镜像构建模型服务镜像，并在维护窗口内核对任务、备份、升级及验收。

本交付件没有导出目标机现成的 `2.1.1-serving` / `2.1.1-910b` 镜像。`2.1.1` 增量包自带当时的前端 `dist`，按文档从本地基础镜像构建不需要重新联网安装前端依赖。需要恢复现场业务数据时，还须取得同一部署对应的备份、主密钥和对象存储访问权限。旧版分离式部署模板与服务器实施记录仅供参考。
