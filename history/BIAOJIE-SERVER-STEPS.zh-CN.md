# 标界目标服务器实施清单

更新日期：2026-11-08，时区 Asia/Shanghai。
本文件记录用户返回的实际服务器结果；尚未执行的步骤不视为验收完成。
后续部署采用统一 Compose，包含 PG、Redis 和应用。

## 已完成

- [x] 检测麒麟 V10、aarch64、内核 4.19、约 1.5 TiB 内存。
- [x] 确认平台专用物理 NPU 0、1，设备组 GID 1000。
- [x] 记录驱动 25.5.1、CANN 8.5.2，尚未验证训练容器。
- [x] 第二块 NVMe 按用户授权创建单分区和 ext4，挂载 `/data/nvme1`。
- [x] 将第一块盘的只读、未回放日志视图复制至第二块盘，
      校验文件内容及属性，返回 `BACKUP VERIFIED`。
- [x] 第一块盘在授权后回放日志并修复孤儿链表、位图和计数错误。
- [x] 修复后再次执行 `e2fsck -fn`，五个阶段无错误，退出码 0。
- [x] 第一块盘挂载 `/data/nvme0`，核验为 ext4、rw、noatime。
- [x] 两块盘均写入 UUID 挂载配置，原 fstab 已备份。

## 当前磁盘布局

| 设备 | 挂载点 | 文件系统 UUID | 用户返回可用空间 |
|---|---|---|---|
| `/dev/nvme0n1` | `/data/nvme0` | `0ef194cf-6696-47eb-802a-34e52805f2e5` | 约 2.2T |
| `/dev/nvme1n1p1` | `/data/nvme1` | `d47a1535-ad35-4a20-9a5c-2e0e9d9682b2` | 约 2.4T |

第一块盘原有 dataset、database、docker、LLM、wsg 目录保留。
备份目录为 `/data/nvme1/backups/nvme0-20261108/files`，
校验及修复日志保存在其上级目录。该副本对应修复前的只读视图，
不是修复后的完整磁盘镜像；修复后不得用带删除操作的同步覆盖这份副本。

## Docker 和 Compose

- [x] 查询已启用的软件源、可安装版本及 Docker systemd 服务定义：

```sh
sudo yum repolist enabled
sudo yum --showduplicates list docker-engine docker-compose docker-compose-plugin
sudo systemctl cat docker
```

这些命令不安装或升级软件；yum 可能更新软件源元数据缓存。
软件源不可达或缺少候选包时，保留报错并准备麒麟 ARM64 匹配的离线安装包。

本机返回的软件源仅有 Docker Engine 18.09 补丁版本、Python Compose 1.22，
无 Compose 插件候选。已收到脱敏检查报告：实际程序为 `/usr/bin/dockerd`，
仅有 `--live-restore` 选项；零容器，现有 Docker 数据约 2.3 MB；
daemon.json 含 `default-runtime`、`runtimes`，均须保留。
两块 NVMe UUID 正确，containerd、kubelet、docker.socket 均未运行。
候选二进制材料见 `docker-arm64-20261108`；
配套执行与回滚工具见 `docker-upgrade-20261108/README.zh-CN.md`。
服务器已执行首次升级：2026-11-08 09:24 的实机日志显示，
新版因复制的 BuildKit v1 构建缓存不兼容而退出；脚本已确认回滚到
原 Docker 18.09、overlay2、cgroupfs、`/var/lib/docker`。
继续步骤见 `docker-upgrade-fix-20261108/README.zh-CN.md`，
保留复制的缓存后使用 `--retry`，不删除原安装目录或首次备份。
该次尝试未完成新版引擎和容器运行验收，后续结果如下。

2026-11-08 09:34 第二次尝试：新版引擎、Compose、离线加载及 runc
运行已通过，默认 ascend 运行失败，随后确认回滚成功。
昇腾日志明确指出 OCI config.json 为 0666，拒绝其组/其他用户写权限。
最新补丁为 `docker-runtime-fix-20261108/README.zh-CN.md`：
在受管 containerd 启动时恢复 0022 掩码，保留默认运行时及官方二进制，
沿用 --retry、缓存保留和自动回滚。32 项测试及实际 containerd 文件权限
对照测试通过；该次尝试后的实机结果如下。

- [x] 选定 Engine、CLI、Compose 及运行时的具体版本，核验来源和兼容性，
      准备当前安装包、配置与数据的回滚副本。用户已授权 Docker 升级。
- [x] 升级前再次检查当前容器及受影响服务，在维护窗口停止相关进程。
- [x] 将当前 Docker 数据从 `/var/lib/docker` 迁移至独立的新目录；
      绝不复用 `/data/nvme0/docker` 历史目录。
- [x] 保留已有 daemon.json 和 systemd 配置，避免重复设置启动参数。
- [x] 配置磁盘挂载依赖及启动检查，防止磁盘缺席时写入根分区。
- [x] 验证 Docker 版本、数据目录、存储驱动和 Compose；
      不凭安装成功就判定容器可正常运行。

用户返回最新实机输出：`SUCCESS: Docker 29.9.3; Compose 5.7.0;
data-root /data/nvme0/docker-data`，且 `runc and preserved default runtime passed`。
至此引擎升级、Compose 版本及两种运行时的离线 Redis 测试通过。
原默认 ascend 运行时保留，NPU 映射、平台服务及训练仍需后续实机验收。
Docker 原数据、原配置备份和已保留的 BuildKit 缓存暂时保留。

## 平台配置与验收

已下发的目录配置如下；基础服务已启动，宿主机最终持久路径仍须核对：

```dotenv
DATA_ROOT=/data/nvme0/biaojie
TRAINING_DATA_DIR=/data/nvme1/biaojie-training
MODEL_DIR=/data/nvme1/biaojie-models
RUNTIME_REPORT_DIR=/data/nvme0/biaojie/runtime
TRAINING_ENABLED=false
NPU_DEVICE_IDS=0,1
```

新 Docker 数据目录已启用为 `/data/nvme0/docker-data`。

- [x] 导入统一 ARM64 离线包镜像，核验清单。
      用户执行 load-images.sh，在末尾校验 PostgreSQL 时遇到 Image mismatch。
      原校验仅接受 containerd 的 manifest/index ID，缺少 classic config ID
      的兼容处理。小包 compose-image-check-fix-20261108 支持两类固定摘要，
      同时核对归档绑定关系、系统、架构和镜像层；7 项测试与本机 5 镜像实测通过，
      用户已返回目标服务器全部 5 个镜像 Verified，
      末尾为 `All 5 offline images verified.`，本步骤验收通过。
- [x] 用户明确此次为全新部署，不迁移旧平台账号、项目和标注数据。
      新 PG/Redis 使用独立的新数据目录与凭据，保留原盘历史目录和备份。
- [x] 应用已读取部署配置，Web 发布于 `192.168.1.5:28080`，使用内网 HTTP。
      用户已通过页面验证存储连接及读写；密钥不放入共享文档或源码。
- [x] bootstrap、migrate 均返回 Exited (0)，初始化和迁移完成。
- [x] 用户返回 Compose 状态：PG、Redis、API 均 healthy，
      Web、worker、beat 均运行；后续页面验收已确认导入队列被正常消费。
- [ ] 核对宿主机最终持久路径位于规划 NVMe 挂载中。
- [x] 浏览器登录。
- [x] 对象存储连接、读取和写入。
- [x] 创建项目、配置类别、导入图片，导入任务正常完成。
- [x] 矩形框标注、完成标注及 YOLO ZIP 导出。
- [ ] 验证项目成员隔离和多对象存储切换。
- [ ] 验证 PG、Redis 和主密钥备份恢复，以及服务重启后的持久化。

以上四项业务流程由用户于 2026-11-08 确认全部通过。
这次确认不包含 NPU 训练、成员隔离、多存储切换或备份恢复验收。

## 910B2 训练验收

当前 `TRAINING_ENABLED=false`。已交付的五个镜像不包含 trainer；
训练 Dockerfile 仍为模板，须确定兼容的基础镜像和离线依赖后构建，
再在指定卡 0、1 上实测。已有 CPU exporter 不作为 NPU 训练证据。

用户补充确认：服务器仅有上述平台镜像及 Redis 测试镜像；宿主机 Conda
使用 Python 3.14、torch 2.14.1、torchvision 0.29.2、Ultralytics 8.4.200，
未安装 torch_npu。保留该环境，训练采用独立容器。

新增候选验证包 `ascend-training-candidate-20261108`，镜像名
`platform-trainer:cann8.5.2-candidate-20261108`，固定华为公开仓库基础镜像摘要，
内含 CANN 8.5.2、Python 3.11.14、torch 2.9.0、torch_npu 2.9.0.post2，
并提供权重、四张小样本、依赖轮子和校验清单。
已在本地 Linux ARM64、断网、UID 10001 环境验证 CPU ONNX
FP32/opset 18 导出与数值一致性；训练编排测试 14 项通过，
1 项需要真实 PostgreSQL 的行锁测试跳过。镜像校验器 6 项测试通过。
这些是软件验证，不是服务器 NPU 验收；先按包内说明验证物理卡 0。
旧模板尚未针对本候选镜像调整，不用旧脚本直接启用训练。

2026-11-08 首轮卡 0 实测在导入 torch_npu 时失败，尚未开始训练：
UID 10001 在镜像中没有 passwd 记录，PyTorch 缓存路径调用
getpass.getuser() 报 `uid not found: 10001`。
独立小补丁 `ascend-training-uid-fix-20261108` 通过 env-file 设置
USER/LOGNAME，不改原候选镜像或包，也不禁用 torch_npu 自动加载。
同一 ARM64 镜像中已复现原错误；应用补丁后用户名、缓存可写检查和
实际 torch_npu 导入两项回归通过。CANN 属主及日志目录警告仍存在，
未将其认定为此次致命错误。需按补丁 README 在新报告目录重试卡 0，
保持训练关闭；尚未完成服务器 NPU 验收。

第二轮卡 0 实测已解除 UID 导入错误，识别 Ascend910B2，
但在搬移模型时遇到 `aclnnInplaceCopy / Transpose / 561103`，
动态内核配置解析失败，尚未执行训练 epoch。
直接检查原候选镜像确认实际安装 Ascend-cann-A3-ops，
910B 对应 Transpose 配置和二进制缺失；原基础镜像芯片选型遗漏。
新候选 `ascend-training-910b-20261108` 固定同版本官方 910B 基础镜像，
完整重建并建立真实 UID 10001 用户，不覆盖旧标签或宿主机 CANN。
检查程序可在本地拒绝旧 A3 镜像，检查新镜像的真实包信息及 910B
Transpose 配置/二进制。需使用新包 smoke.sh、新目录 r3 重试，
不再用旧 UID 补丁绑定的旧镜像。平台训练继续关闭。

新镜像本地验证：910B 实际包及 Transpose 的 1 份配置、8 个 ELF
二进制检查通过，UID 10001 的 passwd 记录、缓存和 torch_npu 导入通过；
断网 CPU FP32/opset 18 导出以及正/负两张样本的密集预测和检测结果
一致性检查通过。镜像校验器 6 项测试通过。导出的镜像归档已核验
64 个内容哈希及 58 层顺序，配置摘要匹配。以上仍不代表服务器 NPU
算子执行或训练通过，等待 r3 实机报告。

r3 实机日志已识别 910B 算子包并完成物理卡 0 的一个 epoch、
两张图片的验证及指标输出；随后平台指标回调错误退出：
Ultralytics 8.4.203 的 trainer.tloss 为字典，原代码调用 .sum()。
独立补丁 ascend-training-loss-fix-20261108 累加字典 loss，
保留张量/None 行为，使用只读文件挂载，不重传或改写 910B 镜像。
原镜像复现异常；补丁后 5 项真实 torch 回归通过。
相同镜像的显式 CPU 训练、两次回调、best/last 保存、ONNX 导出与
样本数值一致性测试通过。此 CPU 测试单独关闭后端自动加载以避免
无 NPU 的本地框架优化器补丁查询设备；服务器脚本不关闭后端。
须按补丁 README 在新目录 r4 重试卡 0，保持生产训练关闭。
r3 还记录验证 NMS 的 CPU 后处理回退及可选 albumentations 参数提示，
完整 NPU 训练到导出、卡 1 和双卡并发尚未验收。

r4 实机日志确认 loss 回调已通过：物理卡 0 完成训练、最终验证，
保存 best.pt/last.pt，并成功转换 best.onnx；最后的检测结果逐行
一致性比较失败，尚未生成成功报告。密集预测比较已越过，但日志未
保存具体差异。ascend-export-diagnostic-20261108 只读复用 r4 的
权重、ONNX 和原样本，在 CPU 上记录差异；不重训、不放宽校验、
不启用训练。诊断工具 4 项测试及本地已有模型的读取比较通过，
待服务器返回 diagnostic.json 再确定修复。

服务器诊断已返回：两图密集预测均满足原误差约束，第二张图双方
300 个结果均有候选，但按置信度排序后逐行比较失败。新补丁
ascend-export-parity-fix-20261108 改用完整一对一匹配，保持密集
检查及坐标容差，类别精确相同，置信度使用独立严格容差。
测试覆盖排序变化、非一对一候选、全局匹配歧义和真实值差异；
14 项回归及显式 CPU 训练到 ONNX 全流程通过。待 r5 物理卡 0
完整 smoke 报告，再测卡 1；生产训练保持关闭。

r5 物理卡 0 的服务器报告已由用户返回：device-0.json 的 verified、
npu_training、onnx 均为 true；两张样本各 8,400 个密集预测和
300 个检测的一对一匹配均通过。导出为 FP32、opset 18、静态
[1,3,640,640]、免 NMS 输出。该结果仅验收卡 0 的单轮 smoke；
继续使用同一补丁验收卡 1。正式训练镜像固化、Compose 接入和
双卡队列故障验收尚未完成，TRAINING_ENABLED 保持 false。

卡 1 r5 在训练前因设备可用性检查失败。发现单卡脚本将物理号 1
同时用于 ASCEND_RT_VISIBLE_DEVICES；镜像 torch_npu 的 HAL 枚举
路径在数量为 1 时会将编号 1 截为零个设备。已在真实枚举函数上
模拟 HAL 返回数量复现，3 项测试通过。
ascend-device-isolation-fix-20261108 保留物理节点映射，只将容器内
逻辑编号固定为 0，并增加节点、设备数量和极小张量运算诊断。
待卡 1 r6 实机报告确认；未据此认定卡 1 硬件故障，不重跑卡 0。

卡 1 r6 的两份真实报告已由用户返回：训练及 ONNX 均为 true，
两张样本的密集预测和一对一检测匹配均通过。至此物理卡 0、1
均完成单卡 smoke 验收。

ascend-compose-training-20261108 提供正式镜像的离线增量构建、
真实报告合并、原 .env 保留的 .env.training 和统一训练 Compose。
正式镜像 platform-trainer:2.0.1-910b 复用现有 910B 候选镜像，
只固化已验收的 runner 修复；CPU exporter 使用同一镜像并关闭
NPU 自动加载。新增启动工具仅更新指定应用服务，不启停 PG/Redis。
本地 12 项配置/准备测试、14 项 runner 回归、真实临时 PG 上
15 项训练调度/恢复测试及正式镜像 CPU 集成通过。
服务器须先构建、准备，再接入；准备阶段不改变原运行配置。
两卡并发、云端成果交接及在线故障验收仍须在目标服务器完成。

- [ ] 准备匹配实际驱动/CANN/torch_npu 的 ARM64 trainer 镜像，
      固定版本、来源、权重及校验清单。
- [x] 在物理卡 0、1 分别完成 YOLO26n 小样本训练、CPU ONNX 转换和数值验证。
- [ ] 使用实际运行报告启用训练，不伪造报告、不静默使用 CPU 训练。
- [ ] 验证双卡两任务并行、第三任务排队、取消、重试及中断恢复。
- [ ] 断开公网跑通导入、标注、训练、成果下载，并确认训练期间标注可用。

统一 Compose 操作说明见 `biaojie-compose/README.zh-CN.md`。
旧的麒麟补充包记录的是检测时状态；磁盘和授权的最新状态以本清单为准。
