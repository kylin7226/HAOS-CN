# 给 AI 工具的接手说明

本文件面向接手本仓库的 AI 编码工具（以及不熟悉本项目的新贡献者），说明项目是什么、
必须遵守的规则、改完如何验证，以及已经踩过的坑。技术细节不在这里展开，见
[Rock 5B 移植说明](buildroot-external/board/radxa/rock5b/README.md)。

- 2027-01-02 起 stable 线切到新分支 `rock5b-19`：以官方 HAOS `19.0` 为上游基线、内核
  保持已验证的 `6.18.71`、`ROCK5B_REVISION=1`、`ROCK5B_OTA_MIN_VERSION=19.0`、
  `ROCK5B_UPSTREAM_MAJOR=19`；每个新官方版本都从 `r1` 重新起号。该分支的 19.0 正式版
  CI 构建与板端验收尚待完成，以下 dev 与 18.5 实机记录仍是既往验证依据，构建与发布结果
  以对应 CI 为准。

- 本文件最后核对：2027-01-02，实机为 `rock5b-19` 分支的 19.0 dev 镜像
  `19.0.dev533036172020001`（B 槽，提交 `9acfd66`，CI `53303617202` 全绿并发布
  `v2027.01.02-rock5b.53303617202.1`，RAUC 安装签名 bundle 并显式重启，A/B left 3/3
  均 good，A 槽保留 `19.1.dev530461001220001` 可回滚）；上游 `19.0`（`05a7eff`）、
  内核 `6.18.71-haos`、U-Boot `2026.04`。板端完成系统/RAUC/Supervisor/Core、
  26 项只读 API、metrics 令牌与 `/api/public/metrics`、CSP、11 页桌面/390/320
  与独立 `/terminal` 回归；并据此发现 `webapi.py` 终端 WebSocket 上限 4 小于
  5 会话上限，已修正为跟随 `TerminalManager.MAX_SESSIONS` 并补测试，与
  `terminal-client.js` 上限文案一并纳入下一次正式版构建验证。19.0 正式版 CI 与板端
  验收仍待完成。以下 2027-01-01 与 18.5 实机记录保留作为既往验证依据，构建与发布结果
  以对应 CI 为准。

- 本文件最后核对（既往）：2027-01-01，实机为 `rock5b-dev-19` 分支的 19.1 dev 镜像
  `19.1.dev530461001220001`（A 槽，提交 `7857389`，CI `53046100122`，2027-01-01
  经管理器 URL OTA 安装并显式重启，`BOOT_ORDER=A B`、A/B left 3/3 均 good；B 槽保留
  `19.1.dev530226738210001` 可回滚）；内核为 ysp 6.18.71 前向移植系列（109 个
  `rk3588-fwport-*` + 6 个 `rock5b-*`），上游 `home-assistant/operating-system` dev
  `22fca76e`，Buildroot `c3ac9875` 使用 Python 3.12.16；管理器私有依赖锁与门禁已同步
  到 3.12.16，本地 `pytest` 578 项通过、3 项跳过（`unittest` 581 项、3 跳过）；
  6.18.71 实机复核内核启动、槽位 mark-good、管理器 HTTP、Supervisor/Core、
  go2rtc `h264/hevc/mjpeg_rkmpp` 探测 OK、Frigate healthy 且 RKNN 模型加载、
  Redroid `sys.boot_completed=1` 与 Mali-G610 渲染，ASoC/ELD 限速与
  `system-uncached` DMA-BUF heap 生效，dmesg 无 SError/panic。管理器 46 项 API、
  终端与 11 页桌面/390/320 浏览器回归为 `19.1.dev523296158610001` 既往记录。
  以下 18.5 历史记录保留作为既往验证依据；构建、签名和发布结果以对应 CI 为准。
  `rock5b-port` 的 r4（18.5.0.4，仅 ELD 提示限速）已由 CI 构建并进入 stable 索引
  （板端升级页可见该候选版本），尚未装板；构建、签名和发布结果以对应 CI 为准。管理器外挂在 `rock5b-manager` / `rock5b-dev-19` 分支；
  管理器改为首次启动自动初始化（HTTP、全部网卡/IP、端口 58765，默认账号 admin），
  管理设置页可改账号/密码/端口；提供 Supervisor 修复/重启与 Core 启动/重启入口，
  并支持 hostname/timezone/NTP 生产 overlay 写入、回读与失败回滚；新增官方修复建议、
  本地硬盘空间与风扇只读监控、网络 IPv4 官方修改（120 秒宿主计时回退）、
  官方 `version_latest` 版本选用及 CONFIG 导入冲突提示，字节单位统一换算为 KiB/MiB/GiB；
  2026-12-24 参照冬瓜 HAOS 伴侣补入镜像清理、镜像源换源（daemon.json bind 挂载持久化 +
  SIGHUP 热加载回滚）、HA 密码重置、Core 安全模式、加载项仓库增删、recorder 保留天数、
  时间同步/网络检查、Supervisor 启动修复与 journal 限量清理（21 个操作，预览/确认/回读/
  回滚/审计闭环），本地 528 项测试与 fixture 浏览器闭环通过；
  2026-12-24 dev 镜像 `18.5.dev513871031240001` 已 OTA 装板并逐项验证上述能力闭环
  （换源 bind 挂载重启持久化在 `18.5.dev514056943560001` 复核通过）；
  Supervisor 启动修复因实机无 multicast 容器与回读窗口过短曾两次 unknown，
  改为只回读实际存在的系统容器并放宽窗口到 120 秒后，在最终镜像
  `18.5.dev514267047650001`（B 槽）全量回归 9 阶段全部通过；
  HA 密码重置会改真实账号密码，板端未实测。
  2026-12-24 按管理界面完整修订清单 v2（35 项）完成：SSH 停用跨重启持久化
  （drop-in 开机条件 + 开机对账）、终端 WebSocket 加固（应用层心跳、慢客户端背压、
  断线 60 秒接回）、Docker 可回收空间扫描/清理、recorder ANALYZE/REINDEX、
  Core 指定版本升级（上游无锁定项，不提供锁定）、危险操作前自动配置备份、
  Supervisor 更新通道切换、IPv6 字段、周期健康采样与修复历史、Supervisor 任务进度；
  本地 565 项测试通过（3 项跳过），板端实测中发现的 9 个缺陷（#37–#43 及 #35 路径修正）
  已修复，最终镜像 `18.5.dev517216079420001` 经 URL OTA 装板，逐项结果见
  `REVIEW-2026-12-23.md` §9.5 与板级 README。
  dev 镜像
  `18.5.dev511013887570001` 已于 2026-12-23 在 B 槽初步验证自动初始化、HTTP 默认账号登录、
  基础状态/指标、诊断、备份列表、文件浏览、NTP 重启与 Supervisor 重启（其余写操作后续已陆续在板端验证，见板级 README）。
  2026-12-25 四项修订（终端一键连接、tweetnacl 密钥生成、风扇只读、概览/SSH 界面重构）经
  提交 `a004407`、CI `51783452824` 构建为 `18.5.dev517834528240001`，URL OTA 装板 A 槽并
  mark-good；2026-12-26 在该镜像完成全面测试与板端回归（本地 567 项测试、fixture 11 页/8 场景/
  外壳与 SSH 闭环、板端 42 项只读接口回归与 4 项只读配置预览、文件 data/overlay/boot 写闭环、
  宿主时区写入往返、板端下发 keygen.js 在无头 Chrome 纯 HTTP 生成合法 OpenSSH 密钥），未发现
  代码缺陷，未产生新的代码提交与镜像；结果见板级 README「验证状态」。
  2026-12-26 管理器移动端适配（安全区与 `100dvh`、触控目标、抽屉滚动锁、文件/指标卡片布局、
  硬件指标与任务弹窗分页、同源 favicon）本地 568 项测试通过（3 项跳过），fixture 浏览器
  320/390 全页回归无横向溢出、无小于 36px 非复选框控件、无 console 错误；dev 镜像
  `18.5.dev518975954430001`（提交 `4454ae7`，CI 运行 `51897595443`）已 URL OTA 装板到 B 槽
  并 mark-good，板端 390/320 浏览器回归通过（283 条指标/62 条 CPU 子页分页、文件卡片与
  确认弹窗、50 条任务分页、抽屉锁与 favicon），见板级 README。
  2026-12-27 管理器终端 A1+A2（持久 PTY 会话、最多 2 会话与空闲回收、多窗口接入/回放、重命名/关闭、
  独立 `/terminal` 页面、复制/粘贴面板、移动端快捷键栏、字号、全屏、自动重连、正确 shell 环境；
  CSP 放开 xterm 所需内联样式，演示/未登录不加载 xterm 资源）本地 571 项测试通过（3 项跳过），
  fixture 浏览器完成管理器/独立页/移动端/多窗口/复制/重连/演示与未登录闭环，无 console 与 CSP 异常；
  已由 dev 镜像 `18.5.dev520945582370001` 构建装板并完成终端板端验证，见板级 README。
  2026-12-28 管理器交互与文档修订（`demo.sshproof` 中文名、OTA 示例版本、只读文件编辑区、
  演示 11 场景、`log_sources` 8 项名称、终端新建会话确认、文档默认密码脱敏）经提交
  `4f48369`、CI `52329615861` 构建为 `19.1.dev523296158610001`，URL OTA 装板 B 槽并显式
  重启（A 槽保留 `19.0.dev523026564860001`），本地 `pytest` 572 项通过/3 项跳过（1197
  subtests）与板端终端/文件/任务/设置、11 页桌面与 390/320 浏览器、46 项 API 复测通过，
  详见板级 README。
- 本文件与代码不一致时，以代码和 CI 为准，并顺手修正本文件。

## 先读什么

1. [Rock 5B 移植说明](buildroot-external/board/radxa/rock5b/README.md)：板级文件、软件栈、
   构建、发布、维护流程、19.x stable 发布检查清单、验证状态。
2. [内核补丁说明](buildroot-external/board/radxa/rock5b/patches/linux/README)：补丁系列的
   来源、更新方法、配置取舍。
3. `.github/workflows/rock5b-kernel-verify.yml` 和 `rock5b-image-build.yml`：实际构建逻辑，
   两者的头部注释解释了设计原因。

## 项目是什么

本仓库按独立 Rock 5B 发行版维护，目标是把 Home Assistant OS 移植到 Radxa Rock 5B
（RK3588）。不向上游 HAOS-CN 或 home-assistant/operating-system 提交补丁或 PR；上游仓库
只作为构建基线来源：CI 会克隆官方 home-assistant/operating-system 的对应标签，再把本仓库
的 `buildroot-external/` 覆盖上去，所以本仓库里只有叠加层，没有 Buildroot、`scripts/`、
`ota/` 等官方文件。

## 分支的修改目标

总目标：让 Rock 5B 能运行 HAOS-CN，并且这份移植能以较低的成本长期维护，包括自动跟进
官方版本、出问题可以回滚、文档齐全到其他人或 AI 工具可以直接接手。

`rock5b-port` 分支为此要做的事情，以及目前的进度：

| 目标 | 具体要求 | 进度（2026-12-17） |
|------|----------|--------------------|
| 板级移植可用 | 内核、U-Boot、分区布局、启动脚本和构建配置齐全，能生成完整镜像 | 实机已从 eMMC 启动；当前实机 r3（18.5.0.3），r4 源码未构建装板 |
| 硬件能力可用 | 视频编解码（MPP）、2D 加速（RGA）、GPU、风扇温控、NPU 都能工作 | r2 宿主 H26x 三分辨率、MJPEG、RGA 共 28 条硬件链路与 72 项检查通过，原三项故障未复现；VP9/AV1 8/10bit 小样本另 32 项通过，AV1 10bit 循环输入有未解决断言，r3 已装板但循环断言修复尚未实机复验；GPU 初始化、风扇及 Frigate NPU 既往证据保留，GPU 渲染未验 |
| 使用主线内核 | 不使用 Rockchip 的 BSP 内核，厂商驱动以补丁方式前向移植到主线 | 已采用 Linux 6.18.71 |
| CI 可以在 fork 上独立运行 | 不依赖私有脚本仓库；只有完整镜像的签名需要密钥 | 已实现 |
| 发布的镜像可以回滚 | 每个镜像都有签名、在线升级包和校验值；保留按日期命名的历史版本 | 正式 r1/r2/r3 已构建发布，r3 已装板完成冷启动复核；实机 OTA 升级/回滚未验 |
| 跟进官方版本 | 官方发布新的正式版后，手动触发构建对应的 stable 镜像 | 已实现手动 `workflow_dispatch`，定时任务已取消 |
| 修改范围受控 | 只新增 Rock 5B 相关内容，不改上游已有的板级目录 | 只改动了两个上游工作流和 `.gitignore` |
| 文档齐全 | clone 之后可以快速修订和使用，AI 工具可以接手 | 已补齐；实机验证命令已覆盖 GPU、音频日志、NPU、编解码、风扇和网络 |
| 实机验证通过 | 启动、网络、各项硬件功能和在线升级在板子上确认可用 | r2 启动、网络、Core/Supervisor 与正常媒体短流已确认；r3 冷启动复核 jq 正则、`/version` 200、`haos-rock5b-update` ready、槽位 mark-good；VP9/AV1 小样本 10bit 解码像素匹配参考；AV1 循环断言、AFBC、高分辨率 10bit、并发、长稳、GPU 渲染及在线升级仍未验 |

判断一项改动是否符合这些目标时，可以用下面几条衡量：

- **内核侧的硬件能力不能为了省事而删减。** 视频编解码、RGA、GPU、风扇和 NPU 的内核
  驱动是必须保留的。`rockchip-mpp`、`librga`、`ffmpeg-rockchip` 随镜像安装，是当前
  Rock 5B 构建的必选包；应用容器仍可自带不同版本，但不能代替宿主库的验收。
- **优先使用主线上已有的内容。** 主线内核或官方 HAOS 已经提供的功能（例如风扇的
  设备树节点、NPU 的设备树节点），直接使用，不再自己写补丁。
- **改动放在规定的位置。** 板级文件放在 `buildroot-external/board/radxa/rock5b/`，
  构建配置放在 `buildroot-external/configs/rock5b_defconfig`，软件包放在
  `buildroot-external/package/<名称>/`，CI 放在 `.github/`。
- **每次发布的镜像都要能追溯到来源。** 镜像对应的确切提交、上游版本和签名证书要
  记录在构建说明中（历史/版本化发布为 `build-info.txt`，滚动渠道为
  `build-info.<run_id>.<attempt>.txt`）。
- **依赖固件的驱动要考虑加载时机。** HAOS 没有 initramfs，内建的驱动在根文件系统挂载
  之前初始化，读不到放在根文件系统里的固件，也不会重试。这类驱动要编译为模块。

## 内核上的变更

对照基准是官方 home-assistant/operating-system 的 19.0 版本（内核 6.18.71）。除了下面第 1 条的板级
补丁之外，本分支**没有修改内核源码，也没有更换内核版本**，内核上的变更只有下面三类。

1. **新增板级内核补丁。** `buildroot-external/board/radxa/rock5b/patches/linux/` 下有两类
   补丁。109 个补丁 `rk3588-fwport-0001..0109` 来自上游 ysp 仓库，原样引入，没有逐个修改
   补丁原文。它们提供 RK3588 的视频编解码、图像增强、AV1 解码、RGA 驱动、IOMMU 支持，
   以及这些驱动需要的设备树节点。另有 6 个本分支自己维护的补丁：`rock5b-0001` 给 ASoC
   错误日志限速；`0002` 定向回移官方 RGA 1.3.12/1.3.13 CSC 修复，报告版本 1.3.13；
   `0003` 增加 VEPU2 JPEG 后端；`0004` 为 RGA2 高地址 DMA-BUF 前置兼容性预检；
   `0005` 对无显示器时 `snd_parse_eld()` 的 `Unknown ELD version 0` 提示限速；
   `0006` 增加 `system-uncached` DMA-BUF heap。
   RK3588 保留 8bit CSC 寄存器布局和 21bit offset，不启用新芯片的 10bit 能力；原有加固、
   Linux 6.18.71、NPU 和用户态 librga 不变。`0002` 已随 dev 镜像实测缩放；本轮新增
   `0003/0004` 已随 r2 在 MJPEG 与强制 RGA2 正常短流复验，异常路径仍需独立验收；
   `0005/0006` 已随 6.18.71 镜像在 Rock 5B 上验证 ELD 限速与 `/dev/dma_heap/system-uncached`。
   官方全局内核补丁保持原样，先于板级补丁应用。
2. **追加内核配置片段。** 在官方基础配置和官方配置片段之后，追加板级的
   `kernel.config`，按功能分为以下几组：

   | 分组 | 主要选项 |
   |------|----------|
   | 视频编解码（MPP） | `ROCKCHIP_MPP_SERVICE`、`ROCKCHIP_MPP_PROC_FS`、`ROCKCHIP_MPP_RKVENC2`、`ROCKCHIP_MPP_VEPU2_JPEG`、`ROCKCHIP_MPP_RKVDEC2`、`ROCKCHIP_MPP_IEP2`、`ROCKCHIP_MPP_AV1DEC` |
   | 2D 加速 | `ROCKCHIP_MULTI_RGA`、`ROCKCHIP_RGA_ASYNC`、`ROCKCHIP_RGA_DEBUG_FS` |
   | GPU | `MALI_VALHALL`（树外模块，来自 `package/mali-valhall`）；关闭主线的 `DRM_PANTHOR` 和 Rocket NPU 驱动 `DRM_ACCEL_ROCKET` |
   | IOMMU 与内存共享 | `IOMMU_SUPPORT`、`IOMMU_API`、`IOMMU_DMA`、`ROCKCHIP_IOMMU`、`DMA_SHARED_BUFFER`、`DMA_CMA`（256 MB）、`DMABUF_HEAPS_SYSTEM`、`DMABUF_HEAPS_CMA` |
   | 风扇与温控 | `PWM`、`PWM_ROCKCHIP`、`SENSORS_PWM_FAN`、`THERMAL`、`CPU_THERMAL`、`THERMAL_GOV_STEP_WISE`、`ROCKCHIP_THERMAL`、`ARM_SCMI_PROTOCOL`；CPU 频率策略设为 `performance` |
   | NPU 的依赖 | `MODULES`、`MODULE_UNLOAD`、`PM_DEVFREQ`、`DEVFREQ_GOV_SIMPLE_ONDEMAND`、`DEVFREQ_GOV_PERFORMANCE` |
   | 存储 | `MMC_SDHCI_OF_DWCMSHC`（eMMC/SD）、`PCI`、`PCIE_ROCKCHIP_DW_HOST`、`PHY_ROCKCHIP_SNPS_PCIE3`、`NVME_CORE`、`BLK_DEV_NVME` |
   | 网络 | `R8169`（2.5GbE 网卡） |
   | 显示 | `DRM`、`DRM_ROCKCHIP`、`DRM_GEM_DMA_HELPER`、`MEDIA_SUPPORT`、`VIDEO_DEV` |
   | 时钟、电源、输入 | `COMMON_CLK_ROCKCHIP`、`ROCKCHIP_IODOMAIN`、`REGULATOR_FAN53555`、`KEYBOARD_GPIO`、`KEYBOARD_GPIO_POLLED` |

   其中一部分选项在官方基础配置里本来就已启用，片段是把它们显式写出来。CI 会检查
   MPP、RGA、Panthor、风扇、IOMMU 等关键选项在最终配置中是否生效，其余选项未生效时
   只给出警告。媒体产物另由 `.github/scripts/audit-rock5b-media.py` 在 `packages` 及以后阶段
   检查必选编解码组件、AArch64 ELF、必需 SONAME/依赖、目标 RGA 代码与来源一致性，
   以及实际库提供的 ABI 版本；RGA 比较代码/只读数据段以允许正常剥离符号。
   板级 `patches/ffmpeg-rockchip/` 和 `patches/rockchip-mpp/` 由既有全局补丁目录应用；
   审计反向检查实际源码已应用补丁，并隔离父 Git 仓库，避免嵌套构建缓存误通过。
   已有内核配置时要求 MPP 服务和 VEPU2 JPEG 均为 `=y`；仅构建包不能证明内核后端可用。
3. **选择设备树和引导固件。** 使用主线自带的 `rk3588-rock-5b` 设备树，媒体节点由上述
   内核补丁调整；本轮 `0003` 仅原位重类型 JPEG core0，不新增重复 MMIO/MMU 所有者。
   U-Boot 使用主线的 `rock5b-rk3588` 配置，ATF 和 DDR 初始化固件换成
   RK3588 的版本（`rk3588_bl31_v1.40.elf`、`rk3588_ddr_lp4_2112MHz_lp5_2736MHz_v1.12.bin`）。
   U-Boot 没有补丁。

另有两项不属于内核源码，但和内核直接相关：

- **NPU 驱动是树外模块。** `rknpu.ko` 不在内核源码树里，由软件包 `rknpu` 在内核编译
  完成后针对镜像使用的内核单独编译。
- **GPU 驱动是树外模块，CSF 固件打包在模块里。** 厂商 Mali Valhall kbase 编译为
  `valhall_kbase.ko`，由 udev 在根文件系统挂载后加载，设备节点是 `/dev/mali0`。驱动自带
  Mali CSF 固件（`mali_csffw.h`），`rock5b_defconfig` 中的
  `BR2_PACKAGE_LINUX_FIRMWARE_ARM_MALI_CSF` 作为后备保留。

## 构建配置上的变更

`buildroot-external/configs/rock5b_defconfig` 以官方的 `green_defconfig` 为模板，差异
分为两部分。

与 Rock 5B 直接相关的改动：

- 补丁目录、内核配置片段、设备树名、镜像钩子、启动脚本、U-Boot 配置片段，都改为指向
  本板级的文件。
- Supervisor 机型设为 `qemuarm-64`，os-agent 的板名设为 `rock5b`。
- 新增软件包：`ROCKCHIP_MPP`、`LIBRGA`、`MALI_VALHALL`、`RKNPU`、`FFMPEG_ROCKCHIP`、
  `LINUX_FIRMWARE_ARM_MALI_CSF`、`LINUX_FIRMWARE_RTL_8169`（有线网卡 `r8169` 请求的固件
  `rtl_nic/rtl8125b-2.fw`）。

与 Rock 5B 没有直接关系、仍然保留的差异：

- 本配置缺少 18.5 版 `green_defconfig` 中的 `LINUX_FIRMWARE_MEDIATEK_MT7920`、
  `LINUX_FIRMWARE_MEDIATEK_MT7920_BT`、`LINUX_FIRMWARE_MEDIATEK_MT7925_BT` 三项固件。
  18.5 的内核配置里没有 MT7920、MT7925 的驱动，补上固件也不能让对应网卡工作，
  所以暂不跟随，等上游内核启用驱动后再加。
- 本配置没有 `BR2_TARGET_LOCALTIME=""` 这一行。无论有没有这一行，构建脚本最后都会把
  `/etc/localtime` 重新指向 `/mnt/overlay/etc/localtime`，结果相同。

以下几项曾经与官方不同，已经按官方做法处理（2026-12-06）：

- 删除了 `TARGET_ROOTFS_EROFS_DEDUPE`。官方从 18.4 起在所有机型上关闭它，原因是
  `mkfs.erofs` 的去重功能在多种压缩算法混用时可能生成无法解压的数据块
  （上游提交 `6db15344`，erofs/erofs-utils#57）。
- 删除了 `BRCM_PATCHRAM_PLUS`。官方所有机型都没有这一项，本分支里也没有任何地方
  使用这个工具。
- 加入了 `USBIP`（官方从 18.0 起在所有机型上启用）和 `SYSTEMD_LOCALED`
  （官方所有机型都有）。
- 删除了不生效的 `SYSTEMD_VCONSOLE_DEFAULT_KEYMAP=""`，它依赖的 `SYSTEMD_VCONSOLE`
  并没有启用。

## 软件包上的变更

本分支在 `buildroot-external/package/` 下新增了 5 个 Rock 5B 基础软件包，并在
`buildroot-external/Config.in` 中登记。所有下载内容都有以包名命名的 `.hash` 校验文件。
`rock5b-manager` 分支另新增可选宿主管理器外挂 `haos-rock5b-manager`、只读指标采集器
`haos-rock5b-metrics` 及 13 个私有 Python/前端资源包（`haos-manager-*`）；它们均受
`BR2_PACKAGE_HAOS_ROCK5B_MANAGER` 开关联动，关闭时 rootfs 零残留、不改变 HA/Docker 行为。

| 软件包 | 来源和固定版本 | 构建方式 | 说明 |
|--------|----------------|----------|------|
| `rockchip-mpp` | rockchip-linux/mpp，固定提交 `9b56348c`（非发布标签） | CMake 仅构建共享 MPP，依赖 `libdrm`、C++、线程 | 含 VP9/AV1 修复，pkg-config 仍报告 1.3.10；JPEG 选择修复已随 r2 完成正常短流复验 |
| `librga` | airockchip/librga，提交 `2b32edcb`（版本 1.10.6） | 直接安装上游的预编译库和头文件，并自行生成 `librga.pc` | 2D 加速的用户态库。该版本没有发布标签，所以固定到提交 |
| `mali-valhall` | rockchip-linux/kernel `develop-6.12`，提交 `470f9dcc`（Arm DDK g29p1），源码随包存放 | 作为树外内核模块，针对镜像内核编译 | GPU 内核驱动，加载后创建 `/dev/mali0`，配套 libmali 用户态；替代主线 Panthor |
| `ffmpeg-rockchip` | nyanmisaka/ffmpeg-rockchip，8.1 维护提交 `3214b34b`（RELEASE 8.1.3） | 从源码编译，显式依赖 MPP、RGA、libdrm、zlib，关闭外部库自动探测 | 必选 H.264/HEVC/VP9/AV1 硬解、H.264/HEVC/MJPEG 硬编及 RGA 过滤器；与 Buildroot FFmpeg 互斥，r2 正常短流已复验，AV1 10bit 循环输入出现 MPP 断言 |
| `rknpu` | lurenJBD/rk3588-rknn-core，提交 `a6bcdb12` | 作为树外内核模块，针对镜像内核编译 | NPU 内核驱动，加载后表现为一个额外的 `/dev/dri/card*`，不创建 `/dev/rknpu` |
| `librknnrt` | airockchip/rknn-toolkit2，标签 `v2.3.2` | 只下载运行库、头文件和许可证共 5 个文件，直接安装 | NPU 用户态运行库。**可选，默认未启用**，由应用容器自带 |

依赖关系：`ffmpeg-rockchip` 会自动选用 `rockchip-mpp` 和 `librga`。

## 对上游已有文件的修改

本分支修改的上游文件只有三个：

| 文件 | 改动内容 |
|------|----------|
| `.github/workflows/Builder.yml` | 构建目标列表加入 `rock5b`；上游版本固定为 `19.0`；签名材料的检查改为调用 `prepare-rauc-signing.sh`（因此需要私钥）；构建前把 5 个新软件包登记到 `Config.in`；测试任务改为只在构建目标包含 `ova` 时运行 |
| `.github/workflows/rootfs-analysis.yml` | 上游版本固定为正式发布标签；只允许分析 `generic_x86_64`（Rock 5B 没有可对照的官方镜像）；文件比较改为按内容哈希 |
| `.gitignore` | 增加 `__pycache__/` |

Rock 5B 的镜像实际由 `rock5b-image-build.yml` 构建，不经过 `Builder.yml`。
`rock5b-manager` 分支另修改 `rock5b-image-build.yml` 接入管理器 rootfs 审计，并新增
`rock5b-manager-build.yml`、`.github/scripts/audit-rock5b-manager.py` 与管理器回归测试。

## 分支与远程

| 名称 | 内容 | 用途 |
|------|------|------|
| 分支 `rock5b-19` | HAOS 19.x 的 Rock 5B 移植、管理器与文档 | **当前 stable 维护分支**；每个新官方版本从 `r1` 起号 |
| 分支 `rock5b-port` | 18.5 时期的移植与文档 | 历史稳定分支，保留 18.5 Release 对应源码 |
| 分支 `rock5b-dev-19` | 19.x dev 通道镜像 | 上游 `dev` 基线的日常开发与板端验证 |
| 分支 `rock5b-manager` | r3 修订、管理器外挂与专用打包 workflow `rock5b-manager-build` | dev 通道镜像打包与管理器验证 |
| 分支 `dev` | 上游 HAOS-CN 的内容，加上 `rock5b-stable-release.yml` | 仓库默认分支，保留 stable 手动发布入口 |
| 远程 `origin` | `https://github.com/kylin7226/HAOS-CN` | 唯一推送目标，**推送到这里** |

说明：

- `rock5b-stable-release.yml` 已取消定时触发，`dev` 和 `rock5b-19` 上各保留一份相同副本
  （均为手动 `workflow_dispatch`，以 `rock5b-19` 为 `overlay_ref`）。修改它时两个分支都要改。
- `dev` 分支不包含 Rock 5B 的板级代码，不要在那里改移植相关的内容。

## 必须遵守的规则

1. **提交和推送需要用户明确授权。** 未授权时只修改工作区，并在汇报中说明。用户同意提交后，
   提交和推送到 `origin`（唯一推送目标）在同一步完成，不要只提交再询问是否推送。
2. **只推送到 `origin` 指向的仓库**，不强制推送，不删除 Release 或分支，
   除非用户明确要求。
3. **RAUC 签名私钥不能重新生成，不能提交到仓库，不能输出到聊天或日志。** 证书和私钥
   存放在仓库之外，CI 通过仓库 Secret `RAUC_CERTIFICATE`、`RAUC_PRIVATE_KEY` 获取。
   换密钥会让已安装的设备无法在线升级。
4. **不修改上游 ysp 仓库。** `yisding/rock-5b-ysp` 只是补丁系列的参考来源，只读取。
5. **本地环境不使用 sudo，也不假设有 `gh` 命令或 GitHub 令牌。** 需要这些权限的步骤
   交给用户，或改用不需要权限的方式。
6. **操作被权限策略拦截时，不要换方式重试同一操作**，向用户说明原因。
7. **没有在实机上验证过的内容，在文档和汇报中必须写明。** 实机清单见板级 README 的
   「验证状态与已知限制」。Frigate 容器已有 NPU 推理、H.264 硬解和 RGA 过滤路径证据；
   它使用容器内的 FFmpeg 6.0，不证明宿主媒体库或其他格式已通过。
8. **只做被要求的改动。** 不顺手重构，不修改与任务无关的板级目录（`panther`、`sonoff`、
   `orangepi` 等属于上游 HAOS-CN）。

## 工作方式

以下是仓库维护者与 AI 工具协作时的习惯，接手后照此执行。

- **先设计，再动手。** 较大的改动先给出设计方案和步骤清单，用户确认后再实现。改动完成后
  做一次全面自检（对照目标清单、检查关联文件和文档），再汇报。
- **用中文沟通。**
- **关键的技术选型由用户决定**，例如内核路线、引导方式、驱动方案。AI 工具给出候选方案、
  版本号和取舍，不要自行替用户选定。
- **事实以实测为准。** 硬件、内核或运行环境的行为不确定时，先给用户一组可以直接粘贴执行的
  只读命令，由用户在 Rock 5B 实机上运行并贴回输出，再根据结果决定方案。用户具备在板子上
  采集和解读内核与设备树信息的能力。不要凭源码或设备树推断板子上的实际行为，也不要在
  确认环境之前先写代码。
- **结论要有依据。** 涉及版本、发布状态和构建产物时，给出 tag 或 commit 级别的依据，并说明
  如何复核。推送或打标签成功不代表构建或发布完成，要核对实际结果。
- **按用户给定的范围执行。** 用户给出编号清单时逐条照做，标明「先不做」的不做。
- **不在一个难点上反复纠结。** 寻找依赖或资源第二次失败时，停下来报告阻塞点和可选方案，
  由用户决定下一步，同时继续做不受影响的部分。每项结论用成本最低的充分检查验证一次，
  不叠加重复的验证。
- **本地受阻时改用 CI。** 本地因缺少工具或网络问题无法继续时，提议把构建放到 GitHub Actions，
  不要继续修补本地环境。
- **优先复用成熟项目。** 实现一个功能前先查找可以复用的开源项目，列出候选项目和版本号。
  只有在没有项目覆盖时才自己实现。
- **第三方源码固定到正式版本。** 引入第三方源码时，固定到正式发布的标签或确定的提交，
  不跟随 `main`。推荐之前先核对上游仓库的实际状态。
- **补丁式修复返工两轮后，提出重写方案**，而不是继续打补丁。
- **编译产物发布到 GitHub Release**，不提交进仓库。滚动标签用于指向最新版本，按日期命名的
  历史版本用于回滚，两者都要保留；历史版本只增加，不清理。

## 排查 CI 问题

- 用户反馈「CI 又报错」时，先查询当前的运行列表，确认失败的运行和对应的提交，再开始排查。
  用户看到的可能是旧的失败记录。
- 运行页面上的注释（annotation）不需要登录就能查看，失败原因会写在其中。
- 需要完整的任务日志时，可以请用户授权使用其已登录的浏览器查看。不得提取浏览器的
  cookie 或令牌，也不要让用户把凭据贴到对话里。
- 查看日志的授权只用于查看，不包含取消运行、修改仓库设置或发布内容等写操作。

## 改了什么，该怎么验证

提交前必须通过本地单元测试；还可检查语法、文档链接、补丁应用和合成载荷签名，
但这些不能替代完整交叉编译和实机验收：

```bash
python3 -m unittest discover -s .github/tests -v
```

其余验证依靠推送后的 CI。推送触发的镜像构建默认只执行 `config` 阶段，需要更多阶段时
要在提交信息里写标记（工作流匹配的是这次推送中所有提交的信息，取其中最高的阶段）。

| 改动内容 | 推送后自动运行的检查 | 需要新镜像时加的标记 |
|----------|----------------------|----------------------|
| `patches/linux/`、`kernel.config`、板级其他文件 | `rock5b-kernel-verify`：补丁应用、配置符号、编译内核、设备树和全部模块 | `[stage:kernel]`；改了 U-Boot、启动脚本或 `meta` 时用 `[stage:full]` |
| `configs/rock5b_defconfig` | `rock5b-kernel-verify` 和 `rock5b-image-build` 的 `config` 阶段 | `[stage:full]` |
| `package/` 下的软件包 | `rock5b-image-build` 的 `config` 阶段 | `[stage:kernel]`（`rknpu` 在内核阶段才编译）或 `[stage:packages]` |
| `.github/workflows/`、`.github/scripts/`、`.github/tests/` | 单元测试会在 CI 里再跑一次 | 按要验证的阶段选择 |

注意：

- `rock5b-image-build` 只在推送分支为 `rock5b-19`、且改动命中
  `buildroot-external/**`、该工作流、`.github/scripts/**`、`.github/tests/**` 时触发。
  空提交不会触发它；要重新构建，需要有一处实际改动。
- `rock5b-manager-build` 在推送 `rock5b-manager` 分支（同样的路径过滤，另含两个
  image-build workflow 自身）或手动触发时，经本地 `workflow_call` 以 dev 通道、
  full 阶段调用 `rock5b-image-build`，构建提交与分支一致；不占 stable 修订号、
  不改 `rock5b-ota.json`，产物进 `rock5b-dev` prerelease 与日期历史标签。
- `[stage:full]` 的构建需要数小时，会向 `rock5b-dev` 追加本次唯一命名的资产并更新
  Release 说明，不覆盖旧资产；执行前先向用户确认。
- CI 失败时，失败原因会以注释（annotation）的形式出现在运行页面上，不需要登录就能查看。

## 本地环境的限制

- 没有安装 `flex`、`bison` 和 aarch64 交叉编译器，所以本地**无法**运行 `make olddefconfig`
  或编译内核。内核相关的验证全部交给 CI。
- 本地没有完整构建所需的条件，完整镜像只通过 CI 构建。
- 本地只有 `mawk`，没有 `gawk`。
- 本地访问 cdn.kernel.org 等国际站点很慢，不要计划在本地下载内核源码。需要下载时优先
  使用国内镜像（如清华大学镜像站）。
- 缺少系统软件包又没有 root 权限时，可以用 `apt-get download <包名>` 下载，
  再用 `dpkg-deb -x` 解压到用户目录，然后把其中的 `usr/bin` 加入 `PATH`。
- 不带令牌访问 GitHub API 时，每个 IP 每小时只有 60 次请求额度。查询 CI 状态时不要频繁轮询。

## 踩过的坑

- **补丁应用方式有两种，结果可能不同。** CI 的 `rock5b-kernel-verify` 用 `git apply`，
  Buildroot 用 `patch -F0`。本地试应用补丁时，两种方式都要试。
- **本地试应用补丁时要用完整内核源码。** 如果用稀疏检出，除了 `drivers/` 和
  `arch/arm64/`，还需要包含 `net/ipv6`、`net/8021q`、`drivers/bluetooth`（官方全局补丁
  的目标）、所有 `Kconfig*` 文件、顶层 `Makefile`、`scripts/kconfig` 和 `arch/arm64/Makefile`。
- **应用顺序**：先应用官方 `buildroot-external/patches/linux/`，再应用板级
  `patches/linux/`。
- **更新补丁系列时要整体替换。** 上游 ysp 会频繁变基并重新编号，不能混用两次导出的
  补丁。替换时只替换 `rk3588-fwport-*.patch`，本分支自己的 `rock5b-*.patch` 保留。替换后
  还要修改 `.github/tests/test_rock5b.py` 中写死的 ysp 补丁数量（`109`，共两处）；新增本分支
  自己的补丁时，要把文件名登记到同一测试的 `OWN_PATCHES`，否则单元测试会失败。
- **内核大版本不能随意升级。** 官方全局补丁和板级补丁都针对 6.18.x。升级小版本时，
  `rock5b_defconfig` 中的内核版本和 `rock5b-kernel-verify.yml` 中的 `KVER` 要一起改。
- **stable 构建按官方基线和自有修订号去重。** `rock5b-<官方版本>-r<修订号>` 已包含
  镜像、签名包、构建信息、校验清单及 `rock5b-ota.json` 五个资产时，发布工作流直接跳过。
  同基线修正需在板级 `meta` 递增 `ROCK5B_REVISION`；旧 Release 和资产保持不动。
  稳定线的上游主版本由 `ROCK5B_UPSTREAM_MAJOR` 守卫，解析到其他主版本会拒绝构建。
- **同步上游版本时不能无条件覆盖板级内核版本。** stable 构建的
  `sync-rock5b-upstream.py` 只同步 U-Boot 版号；内核只在同系列且上游更高时升级，
  上游更低或相等时保留板级已固定的 `6.18.71`，跨系列直接报错。此前无条件跟随上游会把
  内核降级（19.0 的 `green_defconfig` 为 6.18.70，板级为 6.18.71）；发布前还要确认
  `rock5b_defconfig` 与 `rock5b-kernel-verify.yml` 的内核版本一致。
- **只编译单个模块时，它依赖的模块不会被一起编译。** 内核树内模块（如 `panthor.ko`）
  依赖的 `gpu_sched`、`drm_gpuvm`、`drm_shmem_helper` 在 Linux 6.18 中也是模块。用
  `make <路径>/<名称>.ko` 单独编译时这些依赖模块不会生成，链接阶段报一串符号未定义，
  看起来像是内核源码有问题。校验模块时要像镜像构建一样执行 `make modules`。
- **Mali GPU 的 kbase 与 Panthor 互斥。** 两者都匹配 `&gpu` 设备树节点，同一块 GPU
  只能绑定一个驱动。启用厂商 `MALI_VALHALL`（`package/mali-valhall`，Rockchip
  develop-6.12 BSP 源码，Arm DDK g29p1）时，主线 `DRM_PANTHOR` 关闭；kbase 的
  `of_device_id` 只列 `arm,mali-valhall`，主线设备树写的是 `arm,mali-valhall-csf`，
  包内的 `mali_kbase_core_linux.c` 已补上这一条 compatible。
- **写文档时如实标注验证状态。** 不要把「CI 编译通过」写成「已验证」。
- **Buildroot 的哈希校验文件必须以包名命名。** 文件名要写成 `<包名>.hash`，文件里每条
  校验值的归档名必须与实际下载的文件名一致。命名不对时 Buildroot 会静默跳过校验，
  构建照样成功，所以「构建通过」不能证明下载内容经过校验。
- **Mali 驱动要编译为模块，CSF 固件随驱动走。** kbase 初始化时读取 Mali CSF 固件，
  模块自带一份 `mali_csffw.h`（`CONFIG_MALI_CSF_INCLUDE_FW`），根文件系统的
  `mali_csffw.bin`（`BR2_PACKAGE_LINUX_FIRMWARE_ARM_MALI_CSF`）作为后备。驱动内建时在
  根文件系统挂载前初始化，读不到固件，也不会重试。所以板级片段里写的是
  `CONFIG_MALI_VALHALL=m`，两个工作流会检查 `valhall_kbase.ko` 被编译并安装进镜像。
- **`MALI_VALHALL` 不是主线 Kconfig 符号，`make olddefconfig` 会把它从 `.config` 里丢掉，**
  于是 kbase 的 `obj-$(CONFIG_MALI_VALHALL)` 展开为空、什么都不编译。`mali-valhall.mk`
  用 `MALI_VALHALL_MODULE_MAKE_OPTS` 把它和 `MALI_VALHALL_PLATFORM_NAME` 一起放在 kbuild
  命令行上传入（命令行变量优先于 `.config`）；kernel-verify 与 image-build 因此检查板级
  片段里的这一项，而不是检查内核解析后的 `.config`。
- **没接显示器时 HDMI 音频会刷屏。** 容器里的 PulseAudio 会反复打开两路 HDMI 声卡，
  而没接显示器时 HDMI 音频驱动每次都返回 `-ENODEV`，内核日志每秒增加约一千行，串口
  无法正常使用。板级补丁 `rock5b-0001` 把这条日志限制为每分钟 10 条。遇到类似的刷屏，
  先用 `for p in /proc/[0-9]*; do ls -l $p/fd 2>/dev/null | grep -q /dev/snd && echo "$p $(cat $p/comm)"; done`
  这样的命令找出占用设备的进程，再用 `cat /proc/<pid>/cgroup` 判断它在主机上还是在容器里；
  在容器里时，改主机的配置是无效的。
- **驱动提供什么设备节点要以实机为准。** `rknpu` 包的说明曾经写著可以用 `ls /dev/rknpu*`
  验证，而实机上这个驱动注册的是 DRM 设备，根本没有 `/dev/rknpu`。写验证命令之前先在
  板子上执行一遍。
- **官方基础内核配置面向 RK3566 板，RK3588 新增设备的驱动要逐项确认。** 确认时不能只看
  总开关，还要看接口驱动。Rock 5B 的电源管理芯片 RK806 挂在 SPI 上，基础配置只开了
  `CONFIG_MFD_RK8XX_I2C`，缺少 `CONFIG_MFD_RK8XX_SPI` 时稳压器全部缺失，eMMC 和 SD 卡
  控制器无法初始化，内核停在 `Waiting for root device`。核对方法：从镜像的内核里取出
  最终生效的配置（`IKCFG_ST` 之后是 gzip 压缩的配置），对照设备树中已启用的设备逐项检查。
- **板级片段里写 `=y` 不等于最终生效。** 基础配置里为 `=m` 的符号会限制依赖它的符号。
  Rock 5B 的 `CONFIG_TYPEC_TCPM`、`CONFIG_TYPEC_FUSB302`、`CONFIG_PHY_ROCKCHIP_USBDP` 因为
  基础配置里 `CONFIG_TYPEC=m` 而全部变成模块，要连同 `CONFIG_TYPEC=y` 一起写。改板级
  配置后先看 `rock5b-kernel-verify` 的「Check critical config symbols」步骤，再触发完整构建。
- **串口连接和输入方式以实测为准，完整做法见板级 README 的「连接开发板调试」。** 控制台是
  `ttyS2`、1500000 波特率，用户名 `root`、密码为空（提示 `Password:` 时直接回车）。串口设备
  默认只有 `dialout` 组能读写，没有 sudo 的工具要请用户授权；串口线重新插入或电脑重启后，
  授权会失效，波特率会回到 9600，两者都要重新设置。用脚本向控制台输入命令时，要先单独发一个
  回车，再逐个字符发送并留出间隔（约 0.1 秒），连续快速写入会丢字符。耗时长的命令在板子上
  放到后台执行，把输出写到 `/mnt/data` 下的日志文件，再用 `tail` 分次查看；不要通过串口导出
  大的日志。往板子上传文件的方法是在电脑上启动 HTTP 服务，由板子用 `curl` 下载。
- **串口连不上时，先确认板子本身是否正常，不要把「没有检查」写成「已确认」。** 板子在网络上
  正常（能 ping 通，4357 端口返回 `200`）不代表串口可用：2026-12-08 实测时串口收不到任何
  数据，当天的实机检查因此没有完成。按板级 README 的排查步骤检查后仍不通，就把要在板子上
  执行的命令交给用户，请用户执行后提供输出。
- **内核日志里的报错不一定是故障，先查上游说明再下结论。** 例如
  `rkvdec2_init: No niu aclk reset resource define` 是解码器驱动查找可选复位信号未果的提示，
  上游 ysp 的 `docs/gotchas.md` 把它列为无害的启动信息。排查时先在上游文档里搜索日志原文。
- **设备树和驱动配置正确，不代表外设真的动作。** Rock 5B 的风扇是接在 2 针接口上的两线风扇，
  内核能随温度改变 PWM 输出（板级 README 的「风扇与温控」一节），但风扇是否转动只能靠人观察。
  报告风扇状态时要区分「PWM 输出已变化」和「风扇已转动」。需要人工确认时，直接把档位设定好、
  告诉使用者每一段时间对应的 PWM 值，请使用者观察后回答，不要替使用者下结论。
- **在板子上启动的负载要确认已经结束。** 通过串口输入的命令可能丢字符，压力测试结束后
  用 `pidof` 检查进程是否还在。有一次 8 个 `sha256sum` 进程残留了一个多小时，板子一直满载，
  之后测到的温度和风扇档位都不能反映待机状态。
- **不能通过 `/dev/mem` 读寄存器。** 内核开启了 `CONFIG_STRICT_DEVMEM`，读取 GPIO 等外设
  寄存器会返回 `Bad address`，镜像里也没有 `devmem`。需要引脚电平这类信息时，请用户用
  万用表或示波器测量。

## 当前状态（2026-12-23）

- 2026-12-25 管理器四项修订：终端取消重复输入密码，
  登录会话 + 明确风险确认后一键连接，CSP 显式允许同源 `ws://<Host>`，拒绝原因以固定中文原因帧
  返回；SSH 页密钥生成改用 tweetnacl-js 1.0.3（新增 `haos-manager-tweetnacl` 包，纯 HTTP 可用），
  结果面板提供复制公钥/下载私钥/显示私钥；风扇改为只读监控并删除后端手动写档位接口与界面入口；
  界面外壳及概览、SSH/TTY 页重构（概览数据盘用量改读 `state.disks`，其余页面沿用原布局）。
  本地 567 项测试通过（3 项跳过）；dev 镜像 `18.5.dev517834528240001`（提交 `a004407`，
  CI 运行 `51783452824`）已 URL OTA 到 A 槽并 mark-good，板端验证静态资源/CSP、风扇只读与
  写接口拒绝、数据盘用量、终端免密授权与 WS 交互及 `ticket`/`container_missing` 原因帧；
  登录后浏览器交互与 SSH 确认闭环仍只在 fixture 浏览器验证。
- 2026-12-26 管理器移动端适配：触控目标、安全区/`100dvh`、抽屉滚动锁、文件与指标卡片布局、
  硬件指标 30 条分页、任务弹窗 20 条分页及同源 `/favicon.svg`。本地 568 项测试通过
  （3 项跳过），fixture 浏览器 320/390 全页回归无横向溢出与 console 错误；dev 镜像
  `18.5.dev518975954430001`（提交 `4454ae7`，CI 运行 `51897595443`）已 URL OTA 装板 B 槽并
  mark-good，板端 390/320 浏览器回归通过，无 console 错误与网络失败。
- 2026-12-27 管理器终端 A1+A2：持久 PTY 会话（最多 2 个、空闲 30 分钟回收、内存 200,000 字符回放）、
  多窗口接入与广播、重命名/关闭/断开、独立 `/terminal`、复制/粘贴、快捷键栏、字号、全屏、自动重连、
  正确 shell 环境；授权前预检会话上限/容器目标，失败保留当前连接；CSP 放开 `style-src-elem` 与
  `style-src-attr` 内联样式以支持 xterm 动态主题/选区，脚本仍严格同源；演示与未登录状态不加载 xterm
  资源。本地 571 项测试通过（3 项跳过），fixture 浏览器验证管理器/独立页/移动端/双窗口/复制/重连/
  演示禁用闭环且无 console/CSP 异常；dev 镜像 `18.5.dev520945582370001`（提交 `d7c3879`，CI 运行
  `52094558237`）已 URL OTA 装板 A 槽并 mark-good，板端静态/CSP、宿主持久会话与回放、会话上限与
  失败保留、重命名/关闭、真实 `hassio_cli` 容器终端，以及浏览器管理器/独立页/多窗口/复制/重连/
  全屏/移动端全流程通过，无 console/CSP 异常（HTTP 下无法通过 Clipboard API 回读剪贴板，已验证
  选区高亮与复制状态；剪贴板内容在 localhost 安全上下文验证）。
- 2026-12-23 管理器接入生产 SSH 写入与浏览器端密钥生成：`ssh_live.py` 经 root broker 对
  `/root/.ssh/authorized_keys` 原子写入（0600、root:root）并启停官方 Dropbear（端口固定官方
  22222），CONFIG 来源存在或不可确认时禁写；事务到期 / 重启由 broker `_ssh_guard` 自动回退，
  trial/final 须从真实新 SSH 连接运行 `haos-manager ssh-confirm --transaction <id> --code <code>`
  （用 Dropbear journal 的公钥认证记录核对新连接与指纹），停用须重新输入管理员密码并撤销全部
  网页会话。网页新增 WebCrypto Ed25519 密钥对生成（私钥仅下载一次、不发送到管理器）与 `.pub`
  上传；全仓 493 项测试通过（3 项跳过），隔离演示浏览器检查覆盖生成、预览、应用与模拟确认。
  生产代码尚未构建成镜像或装板，实机写入、重启持久化与新连接确认未验证。
- 2026-12-23 管理器补齐 A/B 启动槽位面板与一键切换并重启：`slots.status` 归一 RAUC `booted`
  （兼容 `kernel.1 (B)`）并读取 `fw_printenv` 的 `BOOT_ORDER` / `BOOT_A_LEFT` / `BOOT_B_LEFT` 与
  `haos-rock5b-update ready` 门禁；`slots.switch` 在 RAUC 空闲、当前槽已 mark-good、目标槽剩余次数
  > 0 时写入并回读 `BOOT_ORDER`，随后经公开 HA CLI 请求重启（不修改尝试次数）。总览「启动槽位」
  同步修正为 A/B。全仓 500 项测试通过（3 项跳过），隔离演示浏览器检查覆盖面板渲染与刷新；
  生产代码尚未构建成镜像或装板，实机槽位读取与切换重启未验证。
- 2026-12-23 管理器 dev 镜像 `18.5.dev511013887570001`（提交 `f6a6e45`，CI 运行 `51101388757`）
  已下载校验并手动 RAUC 安装到 B 槽；重置 B 尝试计数后从 B 启动并 mark-good。板端确认首次自动初始化、
  HTTP 默认账号登录、`/api/state` 与 `/api/metrics`、诊断 overview/storage/jobs/core、备份列表、
  文件根与 `/mnt/data` 浏览、宿主配置预览，以及经管理器重启 NTP 和 Supervisor（重启后 healthy）。
  SSH 写入、备份增删恢复、宿主配置实际写入、服务 stop/start、宿主重启/关机、加载项/容器变更、
  URL OTA、终端与文件写入仍未在板端验证。
- 2026-12-22 管理器补齐故障修复与宿主基础参数写入：Supervisor 非 active 时总览/容器页仍提供
  修复/重启入口（先 `systemctl reset-failed`，再重启并有界等待就绪，超时保持 unknown），
  Core 可单独启动/重启；hostname/timezone/NTP 可在生产模式写入 `/mnt/overlay` 持久化文件并
  回读，失败恢复旧文件，NTP 变更重启 `systemd-timesyncd` 失败时回滚；网络/SSH/管理器自身
  配置仍只读并给出原因。全仓 482 项测试通过（3 项跳过），管理器 263 项；NTP 重启已在板端验证，
  宿主参数实际写入与其余修复入口仍仅通过隔离测试。
- 2026-12-22 管理器补齐 P0-P2 能力：后端能力描述驱动只读页面，不可写项不渲染修改控件；
  新增备份与恢复、宿主重启/关机、Docker/SSH/NTP 服务控制、公开 HA CLI 诊断
  （host/network/resolution/jobs/supervisor/core/storage 只读）、加载项安装/卸载与版本选择、
  独立容器已批准镜像选择、指定 HTTPS 地址 OTA（拒绝私有/回环地址与重定向，2 GiB 上限，
  SHA256 校验后调用 RAUC，不自动重启；绕过标准 stable 索引，共享 boot/SPL/数据不在 A/B
  保护内）。真实 SSH Dropbear 写入、宿主回退守护与新连接证明仍未接入，生产保持只读且页面
  不显示修改控件；网络写入、swap/启动槽/数据盘仍只读。以上除已列板端项外均仅隔离测试验证。
- 2026-12-22 管理器改为首次启动自动初始化：`haos-manager restore` 在配置/凭据缺失时创建默认
  账号 `admin` 与默认口令（本文件不记载）、监听全部网卡和 IP 的 HTTP 端口 58765，已有 v1 监听配置自动
  迁移为通配 HTTP 并保留端口与账号；管理设置页可修改账号/密码（注销全部会话）和 HTTP 端口
  （约 2 秒后重启监听，失败尝试回退）。自动初始化与通配监听已在 dev 镜像板端验证，
  设置页账号/密码/端口变更仍仅通过隔离测试。
- 2026-12-17 管理器容器页补齐加载项列表、受控 start/stop/restart/update/logs 入口（均经官方
  HA CLI，options 明确禁用，嵌套 options 脱敏），并为运行中的受管 addon 容器增加「进入容器」
  按钮，点击后跳转终端页并预选对应容器。全仓 435 项测试通过（3 项跳过），管理器 216 项；
  已通过隔离 fixture 与本地演示浏览器检查，尚未在 Rock 5B 实机验证。
- 2026-12-16 管理器分支完成两轮评审修复：14 项代码审查问题与 5 项架构薄弱点已修复。
  包括会话代际防陈旧响应、终端授权本地预留与 broker 失败回滚、broker 登录/终端授权成功
  审计、审计有界只读尾部随快照下发、快照补充运行时间/网络接口/启动槽位/管理器版本/监听
  信息并在失败时降级 N/A、本地 root `passwd` 改密、CPU 写入改为仅 fixture（生产后端
  禁用）、任务未预期异常降级 unknown、Docker 响应解析加固、容器 null Health 兼容、vendor
  目录未登记条目审计、移动端侧栏无障碍与本地 xterm 重试。提交已推送 fork 并触发
  `rock5b-manager-build` dev/full 构建，构建结果
  以 CI 为准，管理器及新快照读取仍未实机验证。
- 实机当前为 r3（`18.5.0.3`），已完成断电冷启动复核：jq 正则恢复、`/version` 返回 200、
  `haos-rock5b-update` ready、槽位 mark-good 均通过；r4（`18.5.0.4`，仅 ELD 提示限速）
  源码尚未构建装板，实机 OTA 升级/回滚仍未验（管理器 dev 镜像已于 2026-12-23 手动 RAUC
  安装到 B 槽并启动，见上方 2026-12-23 条目）。
- r2 实测（`18.5.0.2`），串口 1500000/8N1，从 eMMC A 槽启动且 mark-good；Core
  `2026.12.1`、Supervisor `2026.12.0`，healthy/supported 为 true。宿主媒体 28 条硬件
  链路、72 项检查通过，先前内存池告警、MJPEG 失败和 RGA2 映射 EIO 在短流中未复现。
  四个固定 Chromium VP9/AV1 8/10bit 小样本另 32 项通过，NV15 保持 10bit 后逐帧匹配
  软件参考；VP9/AV1 8bit 与 VP9 10bit 各 180 帧，AV1 10bit 单次 82 原始帧。
  AV1 10bit 循环到 180 帧曾出现 MPP slot 断言，不判通过、不外推长稳；原始日志保留。
  结束无 ffmpeg、MPP/RGA 会话，复验内核新增日志为 0。测试路径与完整范围见板级 README。
- r2 曾确认 OTA Unix 服务启动、root/0600 socket、只读挂载和 Supervisor 接管日志；但
  `/version` 为 503，定时检查 unit failed：目标 jq 未编入 Oniguruma，无法执行版本正则。
  r3 的 OTA 修复启用 `BR2_PACKAGE_ONIGURUMA=y`，新增配置与真实 ELF 依赖门禁及回归。
  固定 Buildroot 的目标依赖和 `--with-oniguruma` 已再次查询验证，实际配置门禁正负对照通过。
  r3 装板后已完成冷启动复核，jq 正则、`/version` 与 `haos-rock5b-update` 恢复；
  r2 的正常入口与独立工具均不能自举发现 r3，首次迁移需发布可信签名包后，
  经授权备份、核查槽位并通过既有 keyring/版本/compatible/verity 校验，再手工 RAUC 安装。
  GitHub API 403 限流是另一个外部问题。
  r3 同时已提交 `rock5b-manager` 分支（含管理器外挂），dev 镜像经 `rock5b-manager-build`
  构建；管理器分支全仓含管理器共 435 项通过（3 项跳过），管理器 216 项，计数随并行改动增长，
  引用前以实际运行结果为准。
- r2 控制台 `ha-cli@tty1` 的启动脚本缺执行位，实机 `/usr/sbin/haos-cli` 为 0644，
  `NRestarts=3275`，根挂载没有 noexec。源码只恢复为 0755，内容不变；full CI 同时检查
  源码/目标可执行及内容一致，缺文件、0644、内容漂移与源码缺执行位负对照均被拒绝。
  `systemctl --failed` 会漏掉 auto-restart，复查还须查看 unit 状态与 NRestarts。
  未改板端权限、清日志、停止服务或重启，须在新镜像复验控制台和重试计数。
- 最新日志复查中 Supervisor healthy/supported 为 true；额外安装错误来自重复安装已存在
  的加载项。HDMI 两路 disconnected，模拟声卡播放/录音端点存在，实际播放/录音未验；
  无蓝牙适配器，BlueZ 按条件跳过。GPT 当前校验无错、RTC/NTP 已同步，不修改分区或时钟。
- r3 正式发行树本地 219 项回归通过，无失败或跳过；核心工作流 43 项，
  OTA/Unix 服务/Supervisor 契约 60 项，MPP AV1 36 项与 FFmpeg 解码 3 项。Python 语法、
  文档相对链接及非补丁文件空白检查通过；这些本地结果不等于 CI 或新镜像实机验收。
- 正式 r3 已按授权提交、推送到 fork 并完成构建发布与装板冷启动复核；r4 的提交推送与
  构建以实际授权和 CI 为准。管理器分支的提交推送由用户授权，dev 构建经
  `rock5b-manager-build` 触发；板端操作仍须另行授权。
- r3 修订新增 MPP AV1 参考生命周期与 FFmpeg decoder EOS/drain 的两个 `0002` 补丁。
  MPP 每条 unref 记录失效并清理 reset 半帧状态，必需参考在输出分配和 HAL 输入标记前
  验证，intra 不访问旧参考；FFmpeg 按实际 EOS 结束，末帧只返回一次，有限背压与错误
  传播，flush/close 清理 pending packet 和时间戳。MPP 36 项、FFmpeg 解码 3 项专项
  通过，完整真实函数/public wrappers 经 ASan/UBSan 执行，原源码负对照被拒绝。
  完整固定源码的 0001/0002 系列双引擎零 fuzz/offset 应用，生产审计缺任一 0002 均失败。
  解析、分配和硬件边界包含替身；r3 已装板但尚未实机复验 AV1 循环断言，不能宣称实机
  循环断言已修复或精确根因已闭环。实机验收清单见板级 README。

以下条目保留此前构建和验证的历史，最新状态以上条目为准：

- 提交 `efcd3a5` 构建的镜像（运行编号 `47650467426`）已在实机上从 eMMC 启动，有线网络和
  Home Assistant Core（2026.12.0）正常。启动修复（RK806 的 SPI 驱动）由此确认有效。
  同一次检查还确认了：NPU 驱动自动加载并创建了设备节点（该镜像的 GPU 驱动没有加载，
  NPU 的节点是 `/dev/dri/card1`、`/dev/dri/renderD128`；节点编号随驱动的加载顺序变化，
  GPU 驱动加载之后变为 `card2`、`renderD129`）；MPP、RGA 驱动加载并创建了设备节点；风扇的
  PWM 输出随温度变化，手动设定最高档（PWM 255）和最低档（PWM 120）时风扇都会转动
  （由使用者在板子旁观察确认）。各项的验证命令见板级 README 的「在设备上确认各项功能」。
- 该镜像有三个问题，已在本分支修改。修复包含在镜像 `haos_rock5b-18.5.dev478572833020001`
  中，2026-12-08 使用者在刷入了这个镜像的板子上执行命令，三项修复都已在实机上确认：
  - GPU 没有初始化。Panthor 原先内建在内核里，在根文件系统挂载前读不到固件。现已改为
    模块（`CONFIG_DRM_PANTHOR=m`），两个工作流的检查同步调整。实机上 `panthor` 和它依赖
    的模块自动加载，固件加载成功。
  - 没接显示器时串口被 HDMI 音频的错误日志刷屏。已新增板级补丁 `rock5b-0001` 限制日志
    频率。上游 ysp 的 109 个补丁自 `c23a0df` 起未再改动。实机上 `ASoC error` 的条数是 10。
  - 网卡驱动加载固件 `rtl_nic/rtl8125b-2.fw` 失败（网卡仍可联网）。已在 `rock5b_defconfig`
    中启用对应的固件选项，构建工作流会检查固件已装进镜像。实机上内核日志里不再有固件
    加载失败的记录。
- `47857283302` 产出了上述实测镜像；之后 `92c40b4` 的完整镜像构建 `47966602564` 已通过，
  但尚未实机验收。后续触及构建路径的 dev 推送可能取消同分支正在进行的构建。
  本轮修订已实现 RAUC 私钥隔离、stable 并发判定及滚动渠道清单一致性：构建只使用公钥，
  独立 runner 以发行版 RAUC 签名并验签后发布；通道和并发均检查全部 push 提交；
  渠道资产/清单按 run/attempt 唯一命名，历史标签使用当前发布 attempt，发布禁止同名覆盖。
  完整版本化 Release 保留不动；不完整且已有资产时要求明确恢复，不混合新旧产物。
  延迟签名变量在 builder sudo 之后设置。正式 r1 已使用该流程构建发布，实机 OTA 未验。
  私钥未进入普通构建树、Docker context 或 builder 挂载；签名任务仍信任审核过的仓库代码。
- 既有提交 `92c40b4` 的 `rock5b-kernel-verify`（`47966602586`）和完整镜像构建
  （`47966602564`）均已成功。编译全部模块修复了之前的 Panthor 链接失败。
  后续 `48035410700` 已构建宿主媒体基线，正式 r1 由 `48059357449` 发布。
  本轮 FFmpeg 生命周期、VEPU2 JPEG 和 RGA2 预检补丁已在工作区实现。复审发现的
  FFmpeg 无界积累/空队列无限等待已改为满 cap 先排旧包、当前输入成功提交和有限等待；
  JPEG 已要求单次完整寄存器镜像及最终格式/stride/旋转下完整输入 DMA 范围和 pin 校验。
  新增真实 legacy 框架和固定 HAL 负例，独立复核未发现新的确定 P1/P2。
  2026-12-09 当前工作区全仓 166 项回归通过，无失败或跳过，其中 FFmpeg 3 项、JPEG 8 项、
  RGA CSC/staging 9 项、媒体审计 10 项；宿主 OTA 21 项、Unix socket 服务 21 项及固定
  Supervisor 源码契约 18 项通过，不等于真实容器、HA 界面或板端升级验收。
  固定 MPP HAL 联测依赖本机缓存，新 CI 缺少缓存时会跳过，不能声称相同覆盖。
  发布前 OS/媒体独立复审未发现新的确定 P1/P2；已补齐最终 rootfs 的 Python、OTA 服务
  启用链接及 Supervisor 扩展文件/内容/执行权限门禁，签名流程保持不变。
  上一轮用户授权的提交、推送及 r2 构建已执行；后续 tempio 修正提交 `964df5b` 使用
  真实 `host-tempio-source` 规则，触发正式 full 运行 `48274380085`，已重新核对终态 success。
  r2 已由使用者刷入并完成上述实机复验；本次未独立重新核对完整五项发行资产或 bundle 验签。
- RGA 回移已在重建的 RGA 子树上通过双引擎应用和 host C sanitizer；另以临时测试证书、
  隔离解包的发行版 RAUC 1.15.1 完成合成载荷 verity 打包、双重验签和两套清单校验。
  不使用正式私钥，不代表新 ubuntu-24.04 CI 工具版本、完整镜像或实机 OTA 已验收。
- 宿主发行已增加四段数字版本和独立 OTA 工具：官方 `18.5` + 修订 `r1` 对应
  `18.5.0.1`、标签 `rock5b-18.5-r1`。`haos-rock5b-update` 只自动检查本 fork 的
  完整版本化 stable Release，安装需明确输入版本确认，成功后不自动重启。
  r1 未接管正常 OS 入口，不能用其旧 HA 按钮自举发现 r2。工作区已增加持久化只读
  启动扩展和宿主校验服务，覆盖 HA OS 按钮、`ha os update` 及 Supervisor OS API；
  正常入口只允许本 fork 的兼容正式镜像，忽略旧官方 `ota` 缓存与升级 map。
  Core、Supervisor、官方插件和加载项的版本/镜像来源仍官方。扩展不是官方支持接口；
  服务失败只拒绝 OS，安装函数契约不兼容则拒绝无保护启动，需审查后恢复 Supervisor。
  复审发现明文桥接 HTTP 可被加载项冒充，已移除 TCP 通道，改为仅监听
  `/run/supervisor/rock5b-ota.sock`（生产 root/0600 并核查 peer UID）；Supervisor 固定
  UnixConnector、禁用代理，socket 失败不回退网络。宿主使用 Buildroot 固定 Python 3，
  r2 已确认服务与 Supervisor 启动；有宿主 root/Docker/该挂载权限的加载项不属于此隔离保证。
  已有 Core 镜像的只读禁网容器内，以真实 aiohttp 3.14.5 联测生产 Unix 服务，验证
  peer UID/0600、代理/DNS 隔离、ready/socket 失败拒绝安装与清理；校验 helper 和 RAUC
  仍为替身，不代表正式 Supervisor、HA 界面或板端验收。
  正常安装与独立工具共用 `/run/supervisor/rock5b-update.lock`，持锁到安装结束；
  服务完整校验大小/SHA/签名/compatible/版本/verity，Supervisor 二验传输与安装前槽位。
  r2（18.5.0.2）已完成上述实机短流验收；r3（18.5.0.3）已构建发布并装板完成冷启动复核，
  不覆盖 r1/r2；r4 源码尚未构建装板；管理器外挂在 `rock5b-manager` 分支走 dev 构建。r1 状态保持如下：
  `18.5.0.1`（overlay `1a44384`）已由运行 `48059357449` 构建发布，五项资产及 OTA 索引与
  GitHub 摘要/清单一致，记录的证书指纹匹配正式证书；未下载完整 bundle 独立验签，实机
  OTA/回滚未验。此版本不含本轮三个媒体修复。kernel/rootfs 是 A/B，boot/DTB/SPL 共享，
  不能承诺完整回滚。
  初次迁移、命令和安全边界见板级 README「宿主 OTA」。r2 真实 Supervisor 启动接管已确认，
  HA 界面及板端安装/升级未验，版本检查受 jq 故障阻断。

未完成的事项：

- 宿主媒体基线已在 `18.5.dev480354107000001` 实测：四解码 × 三分辨率 12 项、H26x
  CBR/VBR 编码 8 项及复测、四解码 × 两编码 × 三分辨率缩放 24 项和三个强制 RGA 核通过。
  仅 8bit NV12 linear、AFBC off、每项 180 帧短流；每次编码退出仍有 4 条 MPP 内存池告警，
  MJPEG 640×480 编码失败，RGA2 通过 DMA32 staging 成功但仍有映射 EIO 与 CPU 复制。
  该旧基线故障已在 r2 正常短流复验中未复现；高分辨率 10bit、AFBC、4K60、并发、长稳、
  GPU 渲染和在线升级仍未验证，AV1 10bit 循环输入断言未解决。
  NPU 推理、H.264 硬解及同尺寸 RGA 路径此前已在 Frigate 0.18.4 容器中测试；
  不把容器结果当作宿主测试。Frigate 不使用 GPU，也没有修改其代码。
- GPU 驱动加载之后，NPU 的设备节点是 `card2`（内核日志 `on minor 2` 已确认）和
  `renderD129`（2026-12-09 已通过 sysfs 直接核对到 rknpu 驱动）。
- 板级 README 的验证命令按功能分组；状态查询只读，媒体测试、采样间隔及风扇设定会写入，
  执行前确认范围。1080p/2K/4K 各项均需独立记录，不把构建审计或软件回落当成硬件通过。
- `rock5b-dev` 上 2026-11-14、2026-11-15 的镜像由临时密钥签名，不应再使用；
  当前维护不处理或清理历史资产。
- 旧 `rock5b-stable` 和 `rock5b-18.5` 资产保留不动；自有发行以后使用
  `rock5b-<官方版本>-r<修订号>`。工作区实现不代表新镜像已经构建或发布。

## 文档同步约定

| 改动了什么 | 要同步更新 |
|------------|------------|
| 板级文件、软件栈、构建或发布流程、验证状态 | `buildroot-external/board/radxa/rock5b/README.md` |
| 补丁系列的来源、数量、配置取舍 | `buildroot-external/board/radxa/rock5b/patches/linux/README` |
| `rknpu` 包 | `buildroot-external/package/rknpu/README` |
| 协作规则、验证方法、踩坑记录、当前状态 | 本文件 |

新增或修改一项功能时，文档里除了写「是什么、怎么配置」，还要写「如何在设备上确认它
已经生效」。
