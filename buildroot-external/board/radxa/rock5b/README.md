# Radxa Rock 5B (RK3588) 移植说明

本文件是 Rock 5B 移植的总入口。板级移植代码位于分支 `rock5b-19`（18.5 历史源码在
`rock5b-port`，19.x dev 线在 `rock5b-dev-19`）：在官方
[home-assistant/operating-system](https://github.com/home-assistant/operating-system)
之上叠加 `buildroot-external/`；独立宿主管理器已纳入 `rock5b-19` 与 `rock5b-dev-19`
分支。其余文件（`scripts/`、`ota/`、`meta`、
Buildroot 子模块、上游软件包）全部来自官方仓库，不在这里维护。

> **19.0 stable 状态**：`rock5b-19` 分支以官方 `19.0`（`05a7eff`）为基线、内核
> `6.18.71`、`ROCK5B_REVISION=1`、`ROCK5B_OTA_MIN_VERSION=19.0`、
> `ROCK5B_UPSTREAM_MAJOR=19`，含宿主管理器。正式版 `rock5b-19.0-r1`（`19.0.0.1`）
> 已由 CI `53324634363` 构建、签名发布并装板验收；18.5 设备因 OTA 主版本门控不能直接
> 自动升级到 19.x，需刷机或经管理器 URL OTA 手动安装。
>
> **验证状态**：实机当前为 `rock5b-19` 分支的 19.0 正式版 `19.0.0.1`（A 槽，提交
> `0a1819b`，CI `53324634363` 与内核校验 `53324634345` 全绿，RAUC 安装签名 bundle
> 并显式重启进入 A 槽；A/B left 3/3 均 good，B 槽保留 `19.0.dev533036172020001`
> 可回滚）；上游 `19.0`（`05a7eff`）、内核 `6.18.71-haos`、U-Boot `2026.04`。
> 板端复核：RAUC/h/supervisor/Core、`ha os info` 指向 `19.0.0.1` 且
> `update_available: false`、24/26 只读 API（2 项故意传入无效参数）、metrics 令牌与
> `/api/public/metrics`、CSP、11 页桌面/390/320 界面与独立 `/terminal`、5 个并发终端
> 会话及第 6 个按「最多 5 个」拒绝、「进入容器」直达容器会话、硬件节点与
> go2rtc `h264/h265/mjpeg_rkmpp` 探测均通过；前端四个资源 SHA256 与 `0a1819b` 一致。
> 以下 18.5 记录保留作为既往验证依据。
>
> 既往 18.5 记录：实机曾为正式 r3（18.5.0.3），已完成断电冷启动复核：jq 正则恢复、
> `/version` 返回 200、`haos-rock5b-update` ready、A 槽 mark-good；`rock5b-port` 的
> r4（18.5.0.4，仅 ELD 提示限速）源码尚未构建或装板，实机 OTA 升级/回滚仍未验。
> r3 的 AV1/解码边界修复尚未在实机复验。媒体实测证据来自 r2：宿主 FFmpeg 8.1.3 的
> H.264/HEVC 三分辨率编解码、RGA 缩放及 MJPEG 共 28 条硬件链路、72 项检查通过；
> 此前内存池告警、MJPEG 失败及强制 RGA2 映射 EIO 在这些短流中未复现。
> 四个公开 VP9/AV1 8bit/10bit 小样本另通过 32 项检查，10bit NV15 像素匹配软件参考。
> r2 的 AV1 10bit 循环输入出现 MPP 断言，单次 82 帧通过；不能宣称循环/长稳已通过。
> GPU 渲染、AFBC、高分辨率 10bit、并发及 RAUC 实机升级/回滚仍未验。

## 板级目录文件说明

| 文件 | 作用 |
|------|------|
| `meta` | 板级元数据、`ROCK5B_REVISION` 发行修订号、`ROCK5B_OTA_MIN_VERSION` 最低升级版本和 `ROCK5B_UPSTREAM_MAJOR` 稳定线上游主版本守卫；板名 `rock5b`，Supervisor 机型仍为 `qemuarm-64` / `aarch64` |
| `kernel.config` | 内核配置片段，与官方基础配置合并。包含存储、网络、电源管理芯片（SPI 接口）、HDMI、USB-C、IOMMU、MPP/RGA、Mali Valhall kbase、Android binder、风扇、NPU 依赖等选项 |
| `patches/linux/` | 原样保留上游 ysp 的 `rk3588-fwport-0001..0109`，追加 `rock5b-0001`（ASoC 日志限速）、`0002`（RGA 1.3.13 定向回移）、`0003`（VEPU2 JPEG 后端）、`0004`（RGA2 DMA32 预检）、`0005`（ELD 提示限速）和 `0006`（`system-uncached` DMA-BUF heap），见 [patches/linux/README](patches/linux/README) |
| `patches/ffmpeg-rockchip/` | 固定 FFmpeg 源码的编码异步帧/导入 buffer 生命周期修复，以及解码 EOS/drain、背压与 flush/close 清理修复 |
| `patches/rockchip-mpp/` | 固定 MPP 源码的 VEPU2 JPEG HAL 选择修复，以及 AV1 参考生命周期、reset 状态与必需参考校验；保留通用 slot 断言 |
| `uboot.config` | U-Boot 配置片段：LED、NVMe/PCIe/SCSI 支持、Realtek/Gigadevice PHY |
| `uboot-boot.ush` | 生成 `boot.scr` 的脚本：A/B 槽位选择与启动计数、读取 `haos-config.txt` 与 `cmdline.txt`、加载 `rk3588-rock-5b.dtb` 和设备树覆盖、`booti` 启动内核 |
| `cmdline.txt` | 追加到内核命令行的内容：串口控制台 `ttyS2,1500000n8` 和 `tty0` |
| `boot-env.txt` | 写入 boot 分区的 `haos-config.txt`，目前为空 |
| `haos-hook.sh` | 复制 boot 文件、压缩磁盘镜像；CI 延迟签名模式下导出 OTA 载荷与公共证书，供独立 runner 签名 |
| `partition-spl-spl.cfg` | 引导区布局：镜像起点 0 处 16M 的 SPL 区域，不进入分区表 |
| `image-spl-spl.cfg` | SPL 区域内容：`u-boot-rockchip.bin` 写在镜像偏移 32 KiB 处 |
| `rootfs-overlay/` | Rock 5B 宿主更新工具、校验服务和仅检查的定时器，以及板级 Supervisor 启动脚本（只读挂载非官方扩展，接管正常 OS 更新入口，保留官方镜像）；独立管理器的服务、初始化命令和运行目录规则仅由选中 `haos-rock5b-manager` 软件包时安装，不放在板级 overlay 中 |
| `rootfs-overlay/usr/lib/systemd/system/serial-getty@.service.d/1500000n8.conf` | 把 `agetty` 固定为 `-8 1500000`，与 `cmdline.txt` 的 `console=ttyS2,1500000n8` 对齐；systemd 256 的 getty-generator 不传递控制台波特率，上游默认的 `--keep-baud 115200,57600,38400,9600` 会在 SIPEED UARTx4 HS 上落到 57600 7N1 |

板级构建配置位于 [`configs/rock5b_defconfig`](../../../configs/rock5b_defconfig)，要点：

- `BR2_GLOBAL_PATCH_DIR`：先应用官方 `patches/`（ipv6、vlan、btusb），再应用
  本目录的 `patches/`，均以 `patch -F0` 按文件名顺序应用。
- 内核：官方基础配置 `kernel/v6.18.y/kernel-arm64-rockchip.config`，加官方的
  `haos.config`、`docker.config`、`device-support*.config` 和本目录的 `kernel.config`。
- 设备树：`rockchip/rk3588-rock-5b`，开启 DTB overlay 支持。
- U-Boot 2026.04（`rock5b-rk3588`），ATF BL31 和 DDR TPL 来自 `rockchip-blobs` 包。
- 本移植新增的软件包：`rockchip-mpp`、`librga`、`rknpu`、`ffmpeg-rockchip`。
- 根文件系统不开启 EROFS 去重，与官方 18.4 及之后的做法一致。开启去重在多种压缩
  算法混用时可能生成无法解压的数据块。

本配置与官方 `green_defconfig` 的完整差异、内核配置片段的分组说明和各软件包的来源，
见仓库根目录的 [AGENTS.md](../../../../AGENTS.md) 中「内核上的变更」到「对上游已有文件的修改」
三节。

## 软件栈

| 功能 | 实现 | 位置 |
|------|------|------|
| 引导 | U-Boot 2026.04 + ATF BL31 + DDR TPL，组合为 `u-boot-rockchip.bin` | `uboot.config`、`uboot-boot.ush` |
| 内核 | Linux 6.18.71，LZ4 压缩，位于 A/B 两个 `hassos-kernel` 分区 | `configs/rock5b_defconfig`、`kernel.config` |
| 视频编解码 | RKVENC2（H.264/H.265 编码）、RKVDEC2（H.264/H.265/VP9 解码）、IEP2、AV1 解码及 VEPU2 JPEG core0；r2 正常短流已复验，r3 已装板但其 AV1 循环/解码边界修复仍待实机复验，均基于 MPP 服务框架 | 补丁系列，内核内置 |
| 2D 加速 | RGA3 x2 + RGA2（`multi_rga`） | 补丁系列，内核内置 |
| IOMMU | Verisilicon IOMMU 提供者和 Rockchip IOMMU | 补丁系列、`CONFIG_ROCKCHIP_IOMMU` |
| NPU | `rknpu.ko`（lurenJBD/rk3588-rknn-core 主线移植版），设备节点是 `/dev/dri` 下的一个 `card*` 和一个 `renderD*`（编号随驱动的加载顺序变化，见「在设备上确认各项功能」），没有 `/dev/rknpu` | [`package/rknpu`](../../../package/rknpu/README)，树外模块 |
| 用户态库 | 固定版本见下表；r2 正常短流已实测，r3 的 AV1/解码边界修复须在实机复验 | [`package`](../../../package) |
| GPU | 厂商 Mali Valhall kbase 驱动（Rockchip develop-6.12 BSP 的 `drivers/gpu/arm/valhall`，Arm DDK g29p1），与主线 Panthor 二选一；设备节点是 `/dev/mali0`，配套用户态是 libmali 闭源库（镜像不自带，由容器提供）。驱动编译为树外模块 `valhall_kbase.ko`，CSF 固件打包在模块内，原因见下文 | [`package/mali-valhall`](../../../package/mali-valhall/README)、`CONFIG_MALI_VALHALL=m` |
| Android binder | 内核内建 binder IPC 与 binderfs，供容器内的 Android 环境（如 Waydroid）使用。宿主启动时按 `CONFIG_ANDROID_BINDER_DEVICES` 创建 `/dev/binder`、`/dev/hwbinder`、`/dev/vndbinder`；binderfs 不在宿主挂载，由容器在自己的 IPC 命名空间内执行 `mount -t binder binder /dev/binderfs` 后通过 binder-control 节点创建所需设备。尚未在实机上验证 | `kernel.config` |
| 显示 | Rockchip VOP DRM | `CONFIG_DRM_ROCKCHIP` |
| 风扇 | 内核 `pwm-fan` + thermal，直接使用主线 6.18 板级设备树中已有的节点，无需补丁。风扇接口是 2 针 5V DC 接口，由 PWM1（引脚 GPIO0_C0）控制 | `CONFIG_SENSORS_PWM_FAN` 等 |
| 有线网络 | 2.5GbE Realtek RTL8125BG（`r8169`）；驱动请求的固件 `rtl_nic/rtl8125b-2.fw` 由 `BR2_PACKAGE_LINUX_FIRMWARE_RTL_8169` 安装 | `kernel.config`、`configs/rock5b_defconfig` |
| 存储 | eMMC/SD（Synopsys DWC MSHC SDHCI）、M.2 NVMe（PCIe3 x4） | `kernel.config`、`uboot.config` |
| Supervisor | 官方 `hassio` 包，`qemuarm-64` / `aarch64` | `meta`、`configs/rock5b_defconfig` |

固定媒体版本已包含在运行 `48035410700` 的 dev 镜像中，宿主 8bit 短流基线已实测，
见「宿主媒体基线」。本轮针对该基线发现的三个问题修订代码；Linux 6.18.58、
109 个上游内核补丁和 ASoC 补丁、NPU `a6bcdb12` 均保持不变。
已有 `rock5b-0002` 定向回移官方 RGA 1.3.12/1.3.13 的 CSC 系数掩码、默认裁剪恢复、
offset 修复和版本宏修正，实机报告驱动版本 `1.3.13`。这不是完整厂商驱动替换：RK3588 仍使用
8bit CSC 寄存器布局和 21bit offset，不启用新芯片的 10bit 能力，保留原有 USERPTR/fence 等加固。
用户态 librga 仍为 `1.10.6`；本轮新增修复不沿用已有镜像的编译和实测结果。

| 包 | 本轮固定来源/版本 | 说明 |
|----|------------------|------|
| `ffmpeg-rockchip` | `nyanmisaka/ffmpeg-rockchip`，`3214b34b1ab3deebe0ffe071b8441943c2474798` | FFmpeg 8.1.3 维护修复，从源码编译；替换旧 `b187bf52` |
| `rockchip-mpp` | 官方 `rockchip-linux/mpp`，`9b56348cc61393c84662e6d6dd78feae67773a36` | 从源码编译；pkg-config 自报 `1.3.10`，固定提交，**不是新 tag**；替换旧 `1.1.0` tag |
| `librga` | `airockchip/librga`，`2b32edcb` | 不变，API `1.10.6`，安装上游预编译库与头文件 |
| `rknpu` | `lurenJBD/rk3588-rknn-core`，`a6bcdb12` | 不变，树外内核模块 |

补充说明：

- 主线自带的 Rocket NPU 驱动（`CONFIG_DRM_ACCEL_ROCKET`）与 `rknpu.ko` 绑定同一组
  设备树节点，因此 `kernel.config` 显式关闭 Rocket。
- `librknnrt` 是可选包（`BR2_PACKAGE_LIBRKNNRT`），`rock5b_defconfig` 没有启用；
  RKNN 应用所需的运行时库由应用容器自带。
- 无线网卡和蓝牙：`rock5b_defconfig` 带有 `RTL88X2BU`、`RTL8821CU` 驱动和
  Linux 固件包，但没有针对具体网卡型号验证过。

内核补丁系列的来源、更新方法和配置取舍见 [patches/linux/README](patches/linux/README)。

## 独立宿主管理界面（可选外挂，dev 构建，已做板端初步验证）

管理器由非 root HTTP 网页、root 私有 Unix 维护 broker 和只读 Go 指标采集器组成，
不部署成 HA 加载项或容器，也不依赖 HA/Docker 才能登录、读取 journal 或进入宿主终端。
采用 Python、私有 aiohttp 3.14.5、原生中文深色网页及本地 xterm；指标来源为固定 rkmon
v0.4.0 的用户态 exporter 适配，不更换主线内核、NPU、MPP、FFmpeg 或 librga。

管理器是可选外挂组件：仅当构建选中 `BR2_PACKAGE_HAOS_ROCK5B_MANAGER=y` 时才打包。
systemd 单元、启用链接、tmpfiles 与初始化命令全部由包安装命令安装
（源码位于 `package/haos-rock5b-manager/` 的 `systemd/`、`tmpfiles.d/`、`sbin/`），
不再放在无条件生效的板级 rootfs-overlay；私有依赖、xterm 资源与指标 exporter
子包也通过 `depends on BR2_PACKAGE_HAOS_ROCK5B_MANAGER` 受同一开关联动。
不选该选项时 rootfs 不含任何管理器文件、专用用户或服务，不改变 Docker/HA 行为；
CI 审计对关闭变体执行零残留检查，并拒绝板级 overlay 携带任何管理器文件。
该开关化改造仅通过本地 fixture 回归，未做关闭选项的完整 AArch64 构建验证。

**当前状态：部分实现，不是完整计划验收或可发行镜像。** 已有独立认证/broker/PTY、
固定操作与后台任务、容器接管/镜像重建/失败恢复、限量日志、共享指标协议及十一页网页。
两轮评审修复已完成：会话代际防陈旧响应、终端授权本地预留与 broker 失败回滚、登录/终端
授权成功审计、审计有界只读尾部随快照下发、快照身份字段与 N/A 降级、本地 root `passwd`
改密、CPU 写入仅 fixture（生产后端禁用）、任务未预期异常降级 unknown、Docker 响应解析
加固、容器 null Health 兼容、vendor 未登记条目审计、移动端侧栏无障碍及本地 xterm 重试。
容器页已补加载项列表、受控 start/stop/restart/update/logs（均走官方 HA CLI，options 仍禁用，
嵌套 options 统一脱敏），运行中的受管 addon 容器显示「进入容器」按钮并预选终端目标；
总览和容器页新增「故障修复 · Supervisor / Core」面板，Supervisor 非 active 时仍可执行
修复/重启（先 `systemctl reset-failed` 再重启并有限等待就绪，超时保持 unknown 不伪造成功），
Core 可单独启动/重启；宿主基础参数 hostname/timezone/NTP 可在生产模式写入 `/mnt/overlay`
持久化文件并回读，失败恢复旧文件，NTP 变更重启 `systemd-timesyncd` 失败时回滚；
网络地址可通过独立入口经官方 `ha network update` 修改（预览令牌 + 120 秒宿主计时回退 + 新连接确认），
管理器自身配置仍只读并给出原因；SSH 生产写入（启用、新连接确认、停用及其重启持久化）
已在 dev 镜像板端验证（2026-12-25，见下文「验证状态」）。
不可写能力由后端描述驱动：配置页只对声明 `supported/editable/readonly` 可写的字段渲染编辑控件，
只读项仅显示参数表与原因；侧栏文案统一为「状态监控 · 维护操作需确认并记录」。
新增备份与恢复页（官方 HA CLI 列表、完整/部分创建、恢复、删除，显式确认且排队/超时保持 unknown）、
宿主重启/关机、Docker/SSH/NTP 服务启停/重启、公开 HA CLI 与宿主只读诊断（host/network/resolution/
jobs/supervisor/core/storage）、加载项安装/卸载与版本选择（按 CLI help 探测 `--version`）、
独立容器已批准镜像选择；OTA 页新增指定 HTTPS 地址安装入口（拒绝私有/回环地址与重定向、
2 GiB 上限、SHA256 校验后调用 RAUC，不自动重启，绕过标准 stable 索引且共享 boot/SPL/数据不在
A/B 保护内）。真实 SSH 生产写入与浏览器端密钥生成已接入，并已分别在 2026-12-25、2026-12-26 板端验证；
系统页新增 A/B 启动槽位面板（RAUC 状态、U-Boot `BOOT_ORDER` 与剩余启动次数）和一键切换并重启
（复用 `haos-rock5b-update ready` 门禁，写入 `BOOT_ORDER` 并回读后经公开 HA CLI 重启），
A/B 槽位读取已随板端 API 回归验证，槽位切换重启动作未在板端执行；swap/数据盘仍仅只读诊断。
随后又补齐官方 `ha os info` 槽位版本与 `version_pending`、CONFIG USB / `haos-config` 导入冲突提示、
swap 与数据盘只读显示、`ha mounts/time/resolution info` 只读诊断、总览本地硬盘空间监控、系统风扇
（`pwm-fan` cooling device `cur_state` 0–6）监控（2026-12-25 起改为只读，原手动档位写入路径已删除）、
指标与容器字节单位统一换算为 KiB/MiB/GiB、
官方修复建议（`ha resolution info` / `healthcheck` / `suggestion apply`）与 Core 检查/Supervisor 修复入口、
以及直接读取官方 `version_latest` 的 Core / 加载项版本选用；独立容器仍须本地已批准 ARM64 digest，
不按官方版本自动拉取可变 tag。本轮新增的网络写入、修复建议、官方版本选用与各项只读汇总
均已随 19.0 dev 镜像与后续 18.5 dev 镜像在板端逐项验证，详见下文「验证状态」。
2026-12-24 参照冬瓜 HAOS 伴侣页面与 SSH 实测，补入 8 项可移植能力（21 个操作）：
Docker 悬空镜像清理（在用/HA 标签/已批准 digest 保护 + 预览令牌）、Docker 镜像源换源
（daemon.json 经 `haos-manager-docker-conf.service` 种子 + `etc-docker-daemon.json.mount`
绑定挂载持久化到 /mnt/data，SIGHUP 热加载 + 生效回读 + 失败自动回滚，绑定文件原位写入）、
HA 用户密码重置（经 `ha auth reset`，密码不进结果/审计/任务记录）、Core 安全模式重启、
加载项仓库增删（core/local 保护）、recorder 保留天数（YAML 写入 + Core 重启 + 回滚）、
时间同步与固定目标网络连通检查（网关/DNS/镜像源）、Supervisor 启动修复
（重启 + repair + 6 容器回读），另有 journal 按大小/天数限量清理（32–4096 MiB / 1–90 天）。
全部走预览→确认→执行→回读→失败回滚→审计闭环；本地 527 项隔离测试通过（3 项跳过），
并经本地 fixture 演示服务在浏览器逐项验证闭环。
2026-12-24 dev 镜像 `18.5.dev513871031240001` 经局域网下载 + SHA256 校验 + RAUC 安装
OTA 到 B 槽并 mark-good，板端闭环验证通过：全部只读采集有值、镜像源换源往返
（bind 挂载生效、SIGHUP 热加载、生效回读、恢复原配置）、journal vacuum（84.2→81.5 MB）、
镜像清理（HA 镜像全保护；hello-world 预览→清理释放 33637 B）、仓库增删往返、
recorder 10→30→10 天往返（Core 重启回读）、时间同步、网络检查、Core 安全模式往返。
Supervisor 启动修复在前两个镜像多次返回 unknown，根因是实机无 hassio_multicast 可选插件
容器导致期望集合凑不齐，且 30 秒回读窗口短于实机容器重建时间；改为只回读实际存在的
系统容器并放宽窗口到 120 秒后，在最终镜像 `18.5.dev514267047650001`（B 槽）复验通过，
同镜像全量回归 9 阶段全部通过。HA 密码重置会改真实账号密码，板端仅验证用户列表读取，
重置未实测。换源重启持久化已在第二次 OTA（`18.5.dev514056943560001`，A 槽）复核通过。
第三次 OTA 后 B 槽曾一次启动失败（boot status bad），U-Boot 自动回退 A 槽旧镜像，
回滚保护按设计生效；重新激活 B 槽后启动成功并 mark-good。
2026-12-23 板端初步验证了 dev 镜像 `18.5.dev511013887570001`：B 槽启动并 mark-good、首次自动初始化、
HTTP 默认账号登录、`/api/state` 与 `/api/metrics`、诊断 overview/storage/jobs/core、备份列表、
文件浏览与宿主配置预览，以及经管理器重启 NTP 和 Supervisor（重启后 healthy）；SSH 写入、备份增删恢复、
宿主配置实际写入、服务 stop/start、宿主重启/关机、加载项/容器变更、URL OTA、终端与文件写入未在板端验证。
其余新增能力仍以隔离测试为准。
2026-12-24 至 2026-12-25 按管理界面完整修订清单 v2（35 项）修订后，在 dev 镜像
`18.5.dev516754042390001`、`18.5.dev516904588260001` 与最终镜像 `18.5.dev517216079420001` 上板端验证：经管理器从 GitHub Release 地址 URL OTA（含安装前自动备份）、
SSH 停用与启用（新连接确认）及其重启持久化、终端心跳/断线接回/并发名额、recorder ANALYZE/REINDEX、
Docker 可回收空间扫描与清理（含已接管停止容器的清理）、部分备份的创建/恢复/删除（恢复后回读 Core 为已运行）、
Core 指定版本升级的拒绝路径、Supervisor 修复、宿主重启与周期健康采样。未在板端执行：HA 密码重置、
Core 真实升级、Supervisor 通道切换、IPv6 写入（会改变板端真实账号、版本或网络）；浏览器密钥生成
当时仅用本地演示验证（2026-12-26 已用板端下发的静态脚本在无头 Chrome 纯 HTTP 下验证，无需登录）。
板端管理页面未用浏览器自动化驱动（不把管理凭据交给浏览器自动化），以板端提供的
`app.js` 与仓库文件一致为准；逐项结果见
[REVIEW-2026-12-23.md](../../../package/haos-rock5b-manager/REVIEW-2026-12-23.md) §9.5。
2026-12-25 四项修订：终端取消重复输入密码，登录会话 + 明确风险确认后
一键连接，CSP 显式允许同源 `ws://<Host>`，授权失效、名额上限、容器缺失/未运行/身份未确认、服务不可用等
拒绝以固定中文原因帧返回浏览器；SSH 页密钥生成改用 tweetnacl-js 1.0.3（新增 `haos-manager-tweetnacl` 包，
纯 HTTP 可用，不依赖 WebCrypto，OpenSSH 私钥格式不变，指纹由宿主预览显示），结果面板提供复制公钥、
下载私钥、显示私钥；风扇改为只读监控，删除后端手动写档位接口与界面入口；界面外壳（分组导航、顶栏状态
胶囊、状态行/折叠面板）及概览、SSH/TTY 页重构，概览数据盘用量改读 `state.disks`，其余页面沿用原布局。
本地 567 项测试通过（3 项跳过），fixture 浏览器检查覆盖概览/SSH 渲染、密钥生成与 SSH 预览→应用→
两阶段模拟确认→刷新闭环，无 console 错误。dev 镜像 `18.5.dev517834528240001`（提交 `a004407`，
CI 运行 `51783452824`）已 URL OTA 装板到 A 槽并 mark-good：板端确认首页新外壳与 CSP
`connect-src 'self' ws://<Host>:58765`、`/vendor/nacl-fast.min.js` 200、`/keygen.js` 用 nacl 无 WebCrypto、
`/app.js` 含数据盘卡片与 CSP 违规检测；`cooling_device0`（pwm-fan）`readonly: true` 且为新只读说明，
`config.preview/apply` `service: fan` 返回 `unsupported configuration service`；`disks.data` 用量可读；
终端授权无需密码/confirm 即签发，WS 握手、echo 与断开正常，错误 ticket 返回 `code: ticket`，
不存在的目标返回 `container_missing` 原因帧。登录后的浏览器交互（密钥生成复制/下载/显示、SSH 确认闭环）
未在板端用浏览器自动化验证，仍以 fixture 浏览器检查为准。
2026-12-26 全面测试与板端回归（镜像 `18.5.dev517834528240001`，代码提交 `a004407` 未变）：
本地 567 项测试通过（3 项跳过）；fixture 浏览器覆盖 11 个页面（1440/800/390 无横向溢出）、
8 种故障场景与登录/未初始化门禁、外壳交互（顶栏胶囊、导航、任务弹窗、确认弹窗取消、刷新、
移动端侧栏、注销）、SSH 端口与公钥增删的预览→应用→两阶段模拟确认→回滚、密钥生成复制/显示；
板端只读回归 42 项接口均返回有效数据（8 路日志、11 段诊断、OTA/SSH/槽位/修复/健康与修复历史/
任务/通道/网络/镜像/journal/源/账号/仓库/recorder/官方版本/备份/文件/磁盘扫描/指标、
6 个运行中容器 inspect；`repair.check` 的 `data: {}` 为官方 `ha resolution healthcheck`
无异常时的正常返回），CPU/GPU/MPP/fan 配置预览按设计返回只读/禁用拒绝（共 46 项探测）；
板端文件管理写闭环通过（data/overlay 新建/保存/乐观并发冲突/重命名/下载/分块上传/删除/
确认门禁，只读 root、受保护目录与越权路径拒绝，boot vfat 临时文件确认写入、读取与删除）；
宿主时区写入往返通过（Asia/Shanghai→UTC→Asia/Shanghai，预览 revision、原子替换
`/mnt/overlay/etc/localtime`、回读一致、过期 revision 拒绝，符号链接与 `date` 均恢复）；
板端下发的 `/keygen.js` 与 `/vendor/nacl-fast.min.js` 在无头 Chrome 纯 HTTP
（`crypto.subtle` 不可用）下生成合法 OpenSSH Ed25519 密钥对（`openssh-key-v1` 魔数与
`ssh-ed25519` 公钥结构正确，两次生成不重复）。本轮未发现代码缺陷，未产生新的代码提交与镜像。
2026-12-26 管理器移动端适配：视口加入 `viewport-fit=cover` 与同源 `/favicon.svg`；
≤800px 下按钮与表单控件至少 40px（导航项 44px）、链接至少 36px，复选框 20px 置于
40/44px 标签行内，侧栏抽屉打开时锁定页面滚动；文件页与硬件指标表在窄屏改为带字段标签的
卡片布局，表格横向滚动容器隔离；硬件指标默认展示 30 条并提供「再显示 30 条」「显示全部」，
刷新保留当前条数、切换子页重置；任务弹窗默认展示最新 20 条并提供「显示更多」。
本地 568 项测试通过（3 项跳过）；fixture 浏览器在 390px 与 320px 检查 11 个页面无横向溢出、
无非复选框控件小于 36px、无 console 错误，并验证 311 条指标分页/刷新/切页、文件卡片与
编辑器/确认弹窗、33 条任务分页、抽屉滚动锁及 favicon 200。
dev 镜像 `18.5.dev518975954430001`（提交 `4454ae7`，CI 运行 `51897595443`）已通过管理器
URL OTA 装板到 B 槽并 mark-good（A 槽保留 `18.5.dev517834528240001`，自动配置备份
`pre-ota.url_install-20261226-132721`，slug `fa70ff51`）；重启后 Core `2026.12.3` 与
Supervisor/Docker/SSH/NTP 正常。板端 390/320 浏览器回归 11 页无横向溢出、无非复选框控件
小于 36px、无 console 错误与网络失败：真实 283 条指标初始 30 条、再显示 30 条后刷新保持 60 条、
显示全部 283 条、切页重置 30 条，CPU 子页 62 条同样分页；文件页 11 行卡片布局与重命名/
删除确认弹窗取消正常；任务弹窗 50 条按 20/40/50 分批显示；抽屉滚动锁、同源 favicon 200
与 `viewport-fit=cover` 均通过。
2026-12-27 终端能力修订（A1 正常终端体验 + A2 持久会话与独立页面）：持久 PTY 会话、最多 2 个会话与
空闲回收、多窗口接入/回放、重命名/关闭/断开、独立 `/terminal` 页面、复制/粘贴面板、移动端快捷键栏、
字号调整、全屏、自动重连及正确 shell 环境；授权前预检会话上限与容器状态，失败保留当前连接；CSP 仅放开
xterm 运行所需的 `style-src-elem`/`style-src-attr` 内联样式（脚本仍严格同源）；管理器与独立终端在演示/
未登录状态不加载 xterm 资源。本地 571 项测试通过（3 项跳过），fixture 浏览器验证管理器与独立页面的
宿主终端命令/环境/缩放、会话上限与错误保留、重命名/关闭确认、粘贴、快捷键栏、字号 13↔14px、全屏、
复制选中（含选区高亮与剪贴板内容）、双窗口同时接入与双向广播、断线自动恢复（含一次授权失败重试）、
320/390 移动端无横向溢出且控件 ≥36px、演示/未登录禁用提示，均无 console/CSP 异常。
dev 镜像 `18.5.dev520945582370001`（提交 `d7c3879`，CI 运行 `52094558237`）已通过管理器 URL OTA
装板到 A 槽并 mark-good（B 槽保留 `18.5.dev518975954430001`，自动配置备份
`pre-ota.url_install-20261227-120348`，slug `6c536aa8`）；重启后 OS 版本与 Core/Supervisor/Docker/
SSH/NTP 正常，6 个容器运行。板端验证通过：终端静态资源 200 与 CSP（脚本同源、仅放开 xterm 所需的
`style-src-elem`/`style-src-attr` 内联样式）、宿主持久会话命令/环境/工作目录、断开保留与重连回放、
2 会话上限及失败保留当前连接、重命名/关闭、无效容器目标 400、`hassio_cli` 真实容器终端（`id -u`
为 0）；浏览器完成管理器与独立 `/terminal` 的命令/环境/缩放、自动重连、重命名、第二会话、上限
保留连接、粘贴、快捷键栏、字号 13↔14px、全屏、选区高亮与复制状态、关闭确认弹窗取消/确认、
双窗口双向广播、390/320 移动端无溢出且控件 ≥36px，无 console/CSP/未预期日志异常（仅故意触发的
上限 400 日志）。HTTP 页面无法通过 Clipboard API 回读剪贴板，剪贴板内容已在 localhost 安全上下文
验证，板端验证选区高亮、回退复制状态与无异常。
文件页提供命名 root（data/overlay/boot 可写，etc/root 只读视图）内的浏览、文本编辑、
新建/重命名/删除（不递归）、分块上传与流式下载，逐段 `openat`/`O_NOFOLLOW` 拒绝符号链接、
`..` 与特殊文件，保存用乐观并发校验与原子替换，boot（vfat）写入需额外确认；
2026-12-23 本地全仓 500 项通过（3 项跳过）。
首次启动由 `haos-manager-restore.service` 自动执行 `haos-manager restore`：配置与凭据均缺失时
创建默认账号 `admin` 与默认口令（本文件不记载，首次凭据由发布/部署安全渠道提供）、监听全部网卡和 IP 的 HTTP 端口 58765；已有 v1 监听配置
自动迁移为通配 HTTP 并保留端口与账号；配置与凭据只存在其一或为符号链接时拒绝覆盖。管理设置页
可修改账号/密码（注销全部网页会话）和 HTTP 端口（约 2 秒后重启监听，失败尝试回退旧配置）；
HTTP 凭据在本地网络明文传输，默认密码应立即修改。2026-12-23 已在 dev 镜像板端验证自动初始化、
通配监听、默认账号登录与基础状态/指标接口；Supervisor 修复入口已于 2026-12-25 在板端验证，
hostname 写入与设置页账号/密码/端口变更仍仅在隔离测试中验证；宿主时区写入往返与
NTP 服务重启已于 2026-12-26 在板端验证。
完整 AArch64 打包、私有依赖原生导入与 systemd 启动已由 dev 镜像在板端初步验证；
板端故障救援、设置页写操作与未列出的维护操作仍未验证。本机没有
完整 Buildroot/AArch64 交叉环境（Go 1.27.3 已本地核验，仅用于 vendor 摘要生成），
未在本地运行真实 HTTP/WSS 服务。不要把 fixture 或旧镜像硬件结果
当作全部管理器功能验收；源码位于 `rock5b-manager` 分支并推送 fork，dev 镜像由
`rock5b-manager-build` 触发构建，构建终态与板端验收以 CI 和实测为准；
镜像本身不携带初始化状态文件或凭据，默认账号为 `admin`，默认口令由发布/部署安全渠道提供（本文件不记载），登录后应立即在管理设置页修改。

依赖归档门禁已通过：18.5 基线于 2026-12-09 本地核验 Python 3.12.15、aiohttp 3.14.5、
setuptools 80.9.0、Cython 3.1.2 及其余运行时/构建/前端共 33 个归档与许可证字节
全部同登记的官方摘要一致（清华镜像下载，逐字节校验）；19.0 dev 基线于 2026-12-28
将 Python 更新为 3.12.16（Buildroot `c3ac9875`，从 python.org 下载并核对官方
`python3.hash` 与 LICENSE 字节），其余 32 个归档与许可证摘要保持不变。rkmon 的 Buildroot 规范化
`-go2.tar.gz` vendor 摘要已用官方 Go 1.27.3 与固定 Buildroot 提交的后处理脚本生成，
两次独立运行摘要一致；不用原始 codeload 摘要代替。已用该登记 vendor 归档在本机
Go 1.27.3 下离线（GOPROXY=off）交叉编译板级补丁后的 rkmon-export，产物为静态
AArch64 ELF，模块 Go 测试全部通过；这不是 Buildroot host-go 全量镜像构建。
完整 Buildroot AArch64 镜像构建与私有 Python 原生导入已由 dev 镜像板端初步验证；
未在板端验证的功能仍以隔离测试为准。
私有 Python 运行时检查还要求准确的
Python 3.12.16/AArch64、全部十个分发包版本、加载路径和原生扩展；不得降级绕过。

| 功能 | 当前代码能力与未完成边界 |
| --- | --- |
| 宿主/网络/逐服务环境 | hostname/timezone/NTP 支持生产写入 `/mnt/overlay` 持久化文件并回读，失败恢复旧文件，NTP 变更重启 `systemd-timesyncd` 失败时回滚；网络 IPv4 通过独立入口经官方 `ha network update` 修改，须预览令牌、显式二次确认、120 秒宿主计时回退和新连接确认，确认令牌随 `network.status` 下发；IPv6 支持 `auto/manual(映射官方 static)/disabled` 与静态地址、前缀、网关、DNS（接口表显示 IPv6 字段，确认结果回读 `readback_ok/mismatches`）；管理器自身配置仍只读并给出原因。NTP 服务重启与宿主时区写入往返已在 dev 镜像板端验证；hostname/NTP 写入、IPv4/IPv6 网络变更仅隔离测试验证，未装板 |
| SSH/TTY | 生产后端 `ssh_live.py` 原子写入 `/root/.ssh/authorized_keys`（0600、root:root）并启停官方 Dropbear（固定 22222、仅公钥认证），CONFIG 来源冲突禁写；事务到期 / 重启由 broker 守护回退，trial/final 须从真实新 SSH 连接执行 `haos-manager ssh-confirm`（journal 公钥认证记录核对新连接与指纹，允许 1 秒整秒误差），停用须重新输入管理员密码并撤销全部会话。停用跨重启持久：停用时写入数据分区的 `/mnt/data/haos-manager/ssh-disabled`（根文件系统只读，`/etc` 不可写），官方 `dropbear.service` 的管理器 drop-in 以 `ConditionFileNotEmpty=!` 该标记为开机条件（并要求数据分区先挂载），开机 `haos-manager restore` 对账按已提交状态停止服务并补写标记（仅对经管理器事务明确提交的状态生效；宿主公钥与提交状态不一致则拒绝自动停止）。网页支持浏览器端 tweetnacl-js 1.0.3 Ed25519 密钥对生成（纯 HTTP 可用，不依赖 WebCrypto；私钥仅下载一次、不上传，指纹由宿主预览显示）与 `.pub` 上传。网页终端经 WebSocket 转发 broker 持久 PTY 会话：应用层心跳、慢客户端背压、最多 5 个会话、空闲 30 分钟回收，浏览器断开只取消订阅，支持多窗口接入、重命名/关闭与独立 `/terminal` 页面。实机权限与官方导入流程已单独核对；生产写入、新连接确认与重启持久化的板端结果见下文「验证状态」；救援 TTY 保持只读 |
| HA/Core/Supervisor/addon | 经现有公开 CLI，受管对象按官方版本更新；新增 `core.upgrade` 指定 Core 版本升级（目标须高于当前，不提供降级与自动更新锁定——上游 CLI 无锁定项），`supervisor.channels/channel` 读取与切换 Supervisor 自身更新通道（回读不一致恢复原通道），`jobs.status` 读取 Supervisor 后台任务进度，`health.history` 每 5 分钟健康采样历史（最多 128 条）与 `repair.history` 修复审计；Core 更新、宿主 OTA、独立容器重建与 Core 指定版本升级前自动创建仅含 `homeassistant` 配置目录的备份，备份未在 90 秒内出现在备份列表即阻止操作（结果带 `backup_*` 字段，界面不提供跳过）；动作回读无法证明完成则 unknown；Supervisor 非 active 时仍暴露修复/重启入口，Core 可单独启动/重启；容器页提供 `official.versions` 读取官方 `version_latest`，加载项列表、info/status/logs 与 start/stop/restart/update 已接入并脱敏嵌套 options，运行中的受管 addon 容器可直接进入终端并预选；CLI 5.6.0 不提供 addon options 写命令，明确禁用。本轮新增能力仅隔离测试，板端结果见下文 |
| 独立容器 | 新接管须完整且当前 boot/TTL 有效的受管清单；仅本地已批准 ARM64 digest 的镜像替换，不自动 pull，不支持任意配置/env/端口/卷/设备编辑；失败恢复旧容器，不回退共享数据 |
| 监控 | rkmon 用户态补丁复用解析器，不调用会写 MPP 的原 Snapshot；CPU/内存/NPU/MPP/RGA/devfreq/温控与网络磁盘计数，缺失保留 N/A；容器资源由双样本固定引擎接口采集；字节单位统一换算为 KiB/MiB/GiB（内存使用量并显示百分比），总览新增 `/mnt/data`、`/mnt/boot`、`/mnt/overlay` 容量/已用/使用率/可用监控，风扇档位与温控设备状态监控；Go 模块测试与离线 AArch64 交叉构建已在本地通过，未在 Buildroot 镜像构建或板端对照 |
| CPU/风扇/GPU/MPP 参数 | CPU 固定 policy 仅隔离 fixture 支持临时写入/回读/失败恢复，生产后端已禁用（持久恢复与板端验收未完成），网页不暴露生产写入口；风扇（`pwm-fan` cooling device `cur_state` 0–6）由内核温控自动调速，管理器只读监控（2026-12-25 删除手动写档位接口）；两线风扇无 RPM 读数，档位不代表实际转速；GPU/NPU 调节、MPP interval 与 profiling 仍生产只读 |
| 官方只读汇总与导入冲突 | `ha os info` 槽位版本与 `version_pending`、`ha os config swap info`、`ha os datadisk list`、`ha host disks usage`、`ha mounts info`、`ha time info`、`ha resolution info` 接入 A/B 槽位、总览、诊断页与只读汇总；总览检测 CONFIG USB / `/mnt/boot/CONFIG` / `/mnt/config` 与 `haos-config.service`，提示官方导入会覆盖 `/root/.ssh/authorized_keys` 并与 LiveSSH 冲突。均为只读，仅隔离测试，未装板 |
| 磁盘清理 | 独立容器删除只针对明确接管且停用的对象，固定 ID/短时 token/执行前重查；`disk.scan` 只读扫描悬空镜像、未被容器引用的镜像与构建缓存（可回收字节、`docker system df` 用量），`disk.prune` 凭扫描 token 经 Docker Engine API 清理并回读释放量（容器使用中、`io.hass.*` 标签、本地已批准 digest、回滚事务中的镜像受保护）；`images.clean` 按 ID 清理已批准镜像，`journal.clean` 按 vacuum 大小/时间清理；HA/卷/boot/OTA/回退资产不删除。`disk.scan/prune` 仅隔离测试，`images.clean`、`journal.clean` 已在 dev 镜像板端验证 |
| 文件管理 | 命名 root 相对路径，data/overlay/boot 可写、etc/root 只读视图；逐段 `openat`/`O_NOFOLLOW` 拒绝绝对路径/`..`/符号链接/特殊文件/硬链接写，保护 `/mnt/data/haos-manager`；文本编辑 ≤256 KiB（UTF-8），上传/下载 ≤8 MiB、256 KiB 分块 base64，保存/覆盖用 `expected_sha256`(+mtime) 乐观并发与同目录原子替换并清 setuid/setgid，vfat 跳过 fchmod/fchown；删除仅文件或空目录、不递归，boot 写入需确认；文件变更走 broker 同步分支保留冲突原因并审计最终成败，上传 token TTL 120s、全局 2/每会话 1，重启清理残留临时文件。仅隔离临时目录与 fixture 验证；dev 镜像板端已验证只读根列表、`/mnt/data` 浏览，以及 2026-12-26 的 data/overlay 写入、boot vfat 临时文件写入删除、root broker 写权限、乐观并发冲突、分块上传（小文件）、只读 root 与受保护目录拒绝闭环；未验证 overlay 绑定挂载（`/etc/default`、`/etc/dropbear`、`/root/.ssh`）的持久写入、vfat 权限/属主细节与大文件传输性能/掉电落盘 |

SSH 的独立编辑器使用指纹增删、一次性预览和分阶段确认；试运行保留旧公钥，
收口后需新的连接证明。隔离演示中的确认按钮明确为模拟，后台线程独立计时恢复内存状态；
这不是宿主 systemd 回退守护，不代表真实 SSH 或掉电落盘验收。合成公钥仅用于 fixture，
不会安装到宿主授权文件。刷新后仍可按事务 ID 请求回退，不依赖普通任务的 result。

已只读核对官方 18.5 的 `haos-config`：USB CONFIG 优先，否则使用 `/mnt/boot/CONFIG`；
选中的来源没有 `authorized_keys` 时同样会删除当前公钥并停止 Dropbear。因此合同
阻止任何存在或不可确认的 CONFIG 来源下修改 SSH，而不只比较公钥内容；并发来源变化
拒绝覆盖并报告人工恢复。`/root/.ssh` 与 `/etc/dropbear` 是 `/dev/mmcblk0p7` 的 rw overlay
绑定挂载，Dropbear 固定端口 22222 且 `-s` 禁用密码认证；实机曾通过 `/mnt/boot/CONFIG`
模拟官方导入并用私钥真实 SSH 登录验证（随后清理测试公钥）。管理器生产写入已于 2026-12-25
在 dev 镜像板端验证：上传公钥、trial 阶段从新的 SSH 连接执行 `haos-manager ssh-confirm` 完成提交、
停用后重启仍停用、启用后重启仍启用。

首次启动自动执行，无需手工 init。需要排查时可在本地/串口 root 执行：

```sh
haos-manager check-deps
haos-manager restore
systemctl status haos-manager-restore.service haos-manager.socket haos-manager.service
```

默认监听所有网卡和 IP 的 HTTP 端口 58765（systemd socket 通配地址、IPv6 dual-stack，
`BindIPv6Only=both`，不绑定单一接口），默认账号 `admin`（默认口令本文件不记载，首次凭据由发布/部署安全渠道提供）；浏览器访问
`http://<板子IP>:58765` 后请在「管理设置」页修改账号、密码和端口。仅适用于可信本地网络，
HTTP 登录凭据在局域网内明文传输。凭据位于 `/mnt/data/haos-manager/private/`，网页只能读取
`web/` 下的监听配置；不能取得 Docker socket、HA token 或凭据数据库。
管理员密码只经本地交互或网页登录输入，不应放到命令行、聊天或日志。
变更密码也可使用宿主本地 root 工具 `haos-manager passwd`：先校验当前密码，再交互输入并确认新密码，
原子写回凭据文件，不重启服务；现有网页会话在到期前仍有效，改密后应主动退出登录。
网页「管理设置」页修改账号/密码会注销全部网页会话；修改端口会重写 systemd socket drop-in
并重启 socket 与服务，失败时尝试恢复旧配置。

网页区分总览、系统配置、SSH/TTY、硬件、容器、磁盘、日志、终端及管理设置。
缺失/权限不足/未开启/过期指标显示 N/A 和原因，不用 0% 代替；共享趋势最多保留
450 个采样、每样本 16 个指标，包含 CPU/内存、GPU/NPU 频率与负载、明确归属的温区。
采集不可达保留最后有效采样时间与历史身份，实时卡片 N/A，历史曲线显示缺口而非旧值续线。
GPU/NPU 子页将 Hz/kHz 换算为 MHz，按 thermal/type 区分温度，不把未知 SoC 温区冒充
GPU/NPU 温度；动态 DRM/devfreq 节点与驱动名称来自 exporter info，不固定 render 编号。
驱动版本及节点间物理关联尚未实现/验证，明确 N/A；Panthor fdinfo/profiling 尚未接入。
没有整设备 busy 数据时不把频率或进程忙时冒充整卡利用率。NPU 保留各 Core ID，
Core0/1/2 分开显示，缺核 N/A；最忙核心仅比较有效已报告核心，不是整体利用率，持续
100% 不判为过期。MPP 统计默认不开启，两线风扇无转速读数。未证明可安全恢复的
风扇/媒体写操作只读，救援串口 `ttyS2/1500000` 不由网页修改。

宿主快照补充只读身份证据：运行时间来自 `/proc/uptime`，网络接口来自固定 `ip -json address`
（网关取 `/proc/net/route`、DNS 取 `/etc/resolv.conf`），启动槽位来自只读 `rauc status`，
并兼容 `kernel.1 (B)` 这类 `booted` 格式、结合 `slots` 中 `state=booted` 的 `bootname` 归一为 A/B；
A/B 面板另读取 `fw_printenv` 的 `BOOT_ORDER`、`BOOT_A_LEFT`、`BOOT_B_LEFT` 与
`haos-rock5b-update ready` 门禁结论。管理设置页显示管理器版本、账号名、HTTP 协议、监听范围和端口（只读配置/凭据文件，失败时
降级）。这些读取均为固定 argv 或有界文件读取且失败降级为 N/A，不猜测槽位；操作审计以有界只读尾部（最近 50 条）随快照下发，仅含时间/操作/结果，
不含任何凭据；总览近期事件复用同一审计来源，不生成虚构记录。

ROOT 终端经登录会话和明确风险确认后一键连接（不重复输入密码），授权短时一次性且不出现在 URL 中，拒绝原因以固定中文原因帧返回；授权先本地预留
一次性票再向 broker 申请，broker 失败时回滚本地票，不残留半签发授权；会话上限与容器目标状态在签发授权前预检，失败保留当前连接。
PTY 会话由 broker 保留，浏览器断开只取消订阅，可重连或从独立 `/terminal` 页面/另一窗口接入同一会话，支持重命名、显式关闭与结束进程组；
最多同时保留 5 个会话，空闲 30 分钟自动回收。终端提供复制/粘贴面板、移动端快捷键栏、字号调整、全屏与自动重连，shell 使用
`TERM=xterm-256color`、`COLORTERM=truecolor`、`HOME=/root` 等固定环境；终端拥有真实 root 权限，普通参数白名单不能限制其中的任意命令；
仅审计会话生命周期，不落盘录制输入输出，仅在内存保留最近 200,000 字符用于回放。
受管 Core/addon 的正常操作经官方 HA CLI，加载项面板提供列表、受控启停/重启/更新与脱敏日志，
不读取或修改 addon options；CLI/Supervisor 不可达时禁用对应操作，不获取 token 绕过鉴权、
不通过 Docker 直接重建受管容器。addon 列表中仅当对应受管容器运行中且 Docker 可用时显示
「进入容器」，点击后跳转终端页并预选该容器，终端仍执行固定 `/usr/bin/docker exec -it <ID> /bin/sh`。独立容器可能触发 HAOS
unsupported/unhealthy；不得关闭或隐藏检测。配置/镜像恢复不回退共享数据或数据库。
磁盘不提供格式化、分区、卷删除、system prune 或活动日志截断；清理先预览再重查。

本地网页隔离验收入口（不用 pip/npm 安装，不连接宿主 Docker/SSH，不开放真实 PTY）：

```sh
PYTHONPATH=buildroot-external/package/haos-rock5b-manager/src \
  python3 -m haos_manager demo --port 8765 --demo-vendor "$VERIFIED_VENDOR_DIR"
```

`VERIFIED_VENDOR_DIR` 指向从固定归档解包并按 `assets.lock.json` 核验的本地前端资源
目录（含 xterm.js、xterm.css、addon-fit.js 与 nacl-fast.min.js）；已有安装资源时可省略该参数。演示仅监听本机回环，固定数据不是实机监控，
不接受真实登录凭据、不启动真实 PTY。未初始化/登录场景只展示指引或禁用的演示表单。
本地浏览器已检查指标/趋势、基础参数及 CPU 临时 fixture 保存、日志过滤/暂停/恢复跟随、
加载项列表/日志与运行中 addon 的「进入容器」预选、HA/CLI/Supervisor/Docker 独立故障、
容器接管/重建失败恢复、初始化指引与禁用的登录布局，
并确认 OTA 无合格候选时禁用安装；新增 GPU 600MHz/温度、NPU 三核 0%/12%/持续100%
及 800MHz/温度样本，实际检查缺核 N/A、最忙核心口径、趋势暂停/恢复、断流曲线缺口、
采集不可达仍保留宿主状态及恢复后总览温度；正常页面未见 console 错误。上述均为合成
隔离演示，不等于真实 HTTP/WSS 登录、浏览器 PTY、实际硬件负载或板端故障验收。
正式服务使用 HTTP/WSS（仅可信本地网络），不得用演示替代认证。日志下载可能含秘密，需人工审阅。
OS 更新仅复用现有宿主更新工具，安装与重启分开，不改变签名、锁和 A/B 合同。

## 构建

完整镜像通过 GitHub Actions 构建（Buildroot 在容器中运行）。日常修改后，
在本地运行单元测试即可：

```bash
python3 -m unittest discover -s .github/tests -v
```

2026-12-22 全仓（含管理器）共 482 项回归通过，3 项跳过；其中管理器 263 项通过，
私有依赖另有 14 项合同测试通过。管理器覆盖真实隔离 PTY、Unix broker、认证/会话、
WebSocket 并发握手名额、终端授权本地预留与失败回滚、操作审计有界只读、快照身份字段
与 N/A 降级、本地 root 改密校验、首次启动自动初始化与 v1 监听迁移、管理设置页凭据/端口修改、
标准库 HTTP 演示、容器失败恢复、加载项列表/生命周期/日志
与嵌套 options 脱敏、运行中 addon 容器「进入容器」前端预选及完整合成 rootfs 正反审计；
文件管理另有 32 项专项，覆盖路径/符号链接/特殊文件/保护目录拒绝、只读与 vfat 确认门禁、
文本读取/保存冲突/原子替换与 setuid 清除、分块上传校验和/偏移/过期/重启清理、下载身份校验、
mkdir/rename/delete 规则、broker 同步分支与审计、webapi 限额/流式下载/每会话单上传、
演示路由及前端传输合同；
前端另有会话代际防陈旧响应、移动端侧栏无障碍、本地 xterm 加载重试及 vendor 未登记条目审计。
HTTP 演示不等于真实 HTTP/WSS（正式 HTTP 服务已在 dev 镜像板端初步验证），合成 AArch64 ELF 不等于交叉构建或原生导入；
56 项 SSH 专项覆盖严格公钥解析、内存两阶段事务、超时恢复及损坏记录拒绝；
10 项生产 `LiveSSH` 测试覆盖 CONFIG 冲突、原子 0600 公钥写入、journal 新连接证明、
两阶段换钥、密码停用确认、回退/超时恢复、`ssh.confirm_disable` 派发与 `keygen.js`
私钥兼容性（`ssh-keygen -y -f` 对照）；7 项 A/B 槽位专项覆盖 RAUC `booted` 格式归一、
U-Boot 启动次数与门禁、切换写回读与重启、拒绝不安全切换及前后端合同。全仓 500 项测试通过（3 项跳过）。
Go 采集器模块测试已本地离线通过，dev 镜像指标接口已板端初步验证；板端采集对照、网络
及生产 SSH 宿主计时守护与硬件恢复尚未完成或未板端验证。
SSH 页与浏览器端 tweetnacl 密钥生成已在隔离演示浏览器检查：生成密钥对并填入公钥、复制/下载/显示私钥、
预览差异、应用事务、两阶段模拟确认与刷新均无 console 错误；生产确认命令、停用密码确认与 CONFIG 冲突页面后续已随生产 SSH 板端验证补齐（见下文）；
A/B 槽位面板已在隔离演示浏览器检查渲染、刷新与门禁禁用状态，真实 RAUC / U-Boot 读取已随
板端 API 回归验证，切换重启动作未在板端执行。
原有测试覆盖补丁系列及配置符号、媒体包版本与静态
产物审计、FFmpeg 异步帧/EOS 所有权、JPEG 请求/IRQ/DMA 边界与 HAL 选择、RGA
预检/staging/CSC/版本策略，以及延迟签名、证书隔离、发布与 OTA 安装门禁。
其中宿主 OTA 21 项、真实 Unix socket 服务 21 项、固定 Supervisor 源码契约 18 项；
后者执行原 OSManager/REST handler/Updater 方法，但替身 Job、网络和 D-Bus
不等于真实 Supervisor 容器、HA 界面或板端升级验收。
包含真实父 Git 仓库内嵌构建目录的源补丁正反例，避免未修复缓存被忽略后误通过。
提取实际函数的宿主测试和相关子树双引擎应用不等于完整内核交叉编译或实机验证。
本地测试只使用合成载荷和临时测试证书，不接触正式私钥，不代表实机 OTA 验收。

### 构建工作流

| 工作流 | 触发条件 | 作用 | 所需密钥 |
|--------|----------|------|----------|
| [`rock5b-kernel-verify`](../../../../.github/workflows/rock5b-kernel-verify.yml) | 推送到 `rock5b-19`、`rock5b-dev-19`、`dev`、`main`，且改动了板级目录、`rock5b_defconfig` 或该工作流 | 应用补丁、合并配置、检查符号，交叉编译 `Image`、设备树和全部模块 | 无 |
| [`rock5b-image-build`](../../../../.github/workflows/rock5b-image-build.yml) | 推送到 `rock5b-19`，且改动了 `buildroot-external/**`、该工作流、`.github/scripts/**` 或 `.github/tests/**`；也可手动触发 | 完整的 Buildroot 构建，并发布到 GitHub Releases | 仅 `full` 阶段需要 |
| [`rock5b-manager-build`](../../../../.github/workflows/rock5b-manager-build.yml) | 推送到 `rock5b-manager`（同样的路径过滤），或手动触发 | 经本地 `workflow_call` 以 dev 通道、full 阶段调用 `rock5b-image-build`，构建含管理器外挂的镜像；只发 `rock5b-dev` prerelease 与日期历史标签，不占 stable 修订号、不改 OTA 索引 | 同 `full` 阶段 |

### 构建阶段

推送时通过提交信息里的标记选择阶段：同一次推送里有多个标记时取最高的阶段，
默认只执行 `config`：

| 阶段 | 提交标记 | 内容 | 相对耗时 |
|------|----------|------|----------|
| `config` | 无（默认） | 只生成 Buildroot 配置，确认 `rock5b_defconfig` 能解析 | 短 |
| `packages` | `[stage:packages]` | 构建 `rockchip-mpp`、`librga`、`ffmpeg-rockchip`、`hassio`、`host-tempio`、`os-agent` | 中 |
| `kernel` | `[stage:kernel]` | 上一阶段的内容，加内核和树外模块 `rknpu.ko` | 长 |
| `full` | `[stage:full]` 或 `[full]` | 完整镜像，并发布 | 最长（数小时） |

注意：只改了内核补丁或 `kernel.config` 而不加标记时，`rock5b-kernel-verify`
会编译内核，但 `rock5b-image-build` 停在 `config` 阶段，**不会产出新镜像**。
需要新镜像时，在提交信息里加上 `[stage:full]`。

手动触发 `rock5b-image-build` 时，可以直接选择阶段和通道。

`packages`/`kernel`/`full` 在主体构建前先执行 `host-tempio-source`，与主体构建
使用同一个容器和缓存。两次 `make` 都传入包级参数
`HOST_TEMPIO_GO_ENV='GOPROXY=https://proxy.golang.org'`，覆盖 Buildroot 下载阶段的
`GOPROXY=direct`，避免 `gopkg.in/yaml.v3?go-get=1` 返回 502 后再访问不存在的
Buildroot 镜像归档。下载失败立即终止，输出保留在 `build.log`；不使用 `direct`
回退、不关闭 Go 校验，也不修改 tempio 或 Go 版本。此预检可能需要先构建 host-go，
不是单纯的网络探测；实际依赖下载和完整镜像仍需 CI 验证。

配置生成后，`verify-rock5b-tempio.py` 通过真实 Buildroot 的 `make --print-data-base printvars`
核对 `host-tempio-source` 到 `.stamp_downloaded` 的规则、host-go 下载依赖，以及展开后的
下载环境中最后生效的 GOPROXY。不存在的 `host-tempio-download` 不能通过此门禁；
规则日志保留为 `tempio-rules.log`。本地已用官方 HAOS 18.5（`fc301f55`）及其锁定的
Buildroot（`5c344b37`）生成实际 Rock 5B 配置，验证正确目标/依赖/代理及 HAOS 转发，
并确认旧目标和未覆盖代理均被拒绝。这只验证实际 Make 规则，不证明依赖下载或镜像构建成功。

用户态媒体包在配置中丢失会使构建失败；`packages`/`kernel`/`full` 构建后
调用 `.github/scripts/audit-rock5b-media.py` 检查目标产物、静态 ABI/依赖和 FFmpeg 四个 RKMPP
解码器（H.264/HEVC/VP9/AV1）、三个编码器（H.264/HEVC/MJPEG）、`scale_rkrga`/`vpp_rkrga` 等组件。
本轮增加两包源补丁反向检查，拒绝复用未应用修复的构建缓存；内核已配置时，还要求
`ROCKCHIP_MPP_SERVICE=y` 和 `ROCKCHIP_MPP_VEPU2_JPEG=y`。纯 `packages` 审计没有内核配置时
明确记录未验证内核，不把用户态 MJPEG 组件存在当成后端可用。
`config` 阶段不审计产物。审计强制核对媒体库 SONAME 与关键依赖，并比较目标 RGA 的
`.text`/`.rodata` 与固定来源，允许 Buildroot 正常剥离符号。ABI 检查核对动态依赖与符号版本
标签，不执行运行时符号解析。这仅是**构建审计**，不能替代板上库加载、FD/session 证据
或下文的媒体验收；r3 完整构建已包含并通过审计，r4 仅新增 ELD 限速补丁与相应门禁，
尚未经过完整构建。
既有发布流程使用公钥构建，独立 runner 签名并验签后发布；stable 并发判定与通道选择
检查 push 的全部提交及 head，标记大小写一致；滚动渠道按 run/attempt 使用唯一资产名
与对应校验清单，保留历史资产。正式 r1 已构建发布，实机 OTA 仍未验。

仓库里的官方多机型构建工作流 `Builder.yml` 的目标列表也包含 `rock5b`，但它需要
`GH_PAT`、`UPLOAD_TOKEN` 等密钥，本 fork 的 Rock 5B 镜像不通过它构建。

### 通道与上游版本

| 通道 | 启用方式 | 上游版本 | 发布目标 |
|------|----------|----------|----------|
| dev | 默认 | 固定为 `19.0` | `rock5b-dev` 和一个历史版本 |
| stable | 提交信息带 `[release:stable]`，或手动运行 `rock5b-stable-release` | 官方最新正式版，或 `[upstream:N.N[.N]]` 指定的版本 | `rock5b-stable` 和 `rock5b-<官方版本>-r<修订号>` |

- stable 通道始终执行 `full` 阶段，并需要签名密钥。
- stable 构建前，`sync-rock5b-upstream.py` 会把上游 `green_defconfig` 中的 U-Boot
  版号写入构建树里的 `rock5b_defconfig`（不回写本仓库）；内核只在同系列且上游版号
  更高时跟进，否则保留板级已验证的 `6.18.71`。如果上游换了内核大版本（例如 6.18
  换成 6.20），脚本会报错终止，此时需要先移植补丁系列。
- `rock5b-stable-release` 已取消定时触发，保留手动 `workflow_dispatch`，调用 `rock5b-19`
  上的构建工作流；`dev` 与 `rock5b-19` 上各保留一份相同副本。如果
  `rock5b-<官方版本>-r<修订号>` 已包含全部五个文件，则跳过构建。
  每个新的官方版本都从 `ROCK5B_REVISION=1` 起号；同一官方基线发布修正时，先在本分支
  `meta` 中递增 `ROCK5B_REVISION`；CI 不根据运行次数自动升号。

构建树的组装方式：克隆官方仓库的对应标签，初始化 Buildroot 子模块，把本仓库的
`buildroot-external/` 覆盖上去，构建 `haos-builder` 容器镜像，然后依次执行
`make rock5b_defconfig` 和 `make`。

### 为什么不在本地做完整构建

完整构建需要 Docker、root 权限（容器以 `--privileged` 运行）、交叉工具链和数小时
时间；普通构建只使用公共证书，产物由新 runner 使用稳定的 RAUC 私钥签名。
因此完整镜像只通过 CI 构建，本地仅做回归、静态检查及临时测试证书的合成载荷验证。
需要本地复现时，可以参照 `rock5b-image-build.yml` 的步骤操作，但这条完整路径没有验证过。

## 发布与下载

镜像发布在 fork 仓库的 [Releases](https://github.com/kylin7226/HAOS-CN/releases)：

| Release 标签 | 内容 |
|--------------|------|
| `rock5b-dev` | dev 滚动渠道，每次追加唯一命名的四个资产，说明指向本次构建 |
| `rock5b-stable` | stable 滚动渠道，每次追加唯一命名的四个资产，说明指向本次构建 |
| `rock5b-<官方版本>-r<修订号>` | 自有 stable 发行，例如 `rock5b-18.5-r1`；旧版本化 Release 保留不动 |
| `v<日期>-rock5b.<run_id>.<attempt>` | 历史版本，每次构建一个，保留旧镜像 |

历史版本使用以下标准文件；stable 的历史和版本化 Release 另有 `rock5b-ota.json`，共五个文件：

| 文件 | 用途 |
|------|------|
| `haos_rock5b-<版本>.img.xz` | 完整磁盘镜像，用于刷写 |
| `haos_rock5b-<版本>.raucb` | RAUC 升级包，用于在线升级 |
| `SHA256SUMS.rock5b` | 镜像、升级包和 `build-info.txt` 的 SHA-256 校验值；stable 还包含 OTA 索引 |
| `build-info.txt` | 本仓库提交、上游基线、宿主实际版本、发行修订号、内核/U-Boot 版本和签名证书指纹 |
| `rock5b-ota.json` | 仅 stable：板名、兼容标识、四段版本、基线、修订号、最低升级版本、来源大版本及 bundle 名称/大小/SHA256 |

滚动渠道每次构建追加：`haos_rock5b-<版本>-<run_id>.<attempt>.img.xz`、同名前缀的 `.raucb`、
`build-info.<run_id>.<attempt>.txt` 和 `SHA256SUMS.rock5b.<run_id>.<attempt>`。
Release 说明列出本次四个精确名称；校验清单只对应本次两个镜像和构建说明，不涵盖保留的旧资产。
不删除旧 Release 或资产，也不覆盖其他构建的清单。历史标签按**当前发布 attempt**生成，
只重跑签名/发布 job 时也不会复用旧历史标签；三个发布步骤均禁止覆盖同名资产。
签名前重新检查版本化 stable Release：已完整则保留不动；若有不完整的旧资产，
失败并要求明确的恢复操作，不静默覆盖或拼接新旧清单。

stable 实际版本为 `<官方主版本>.<官方次版本>.<官方补丁号或0>.<修订号>`：
`18.5 + r1 → 18.5.0.1`，同基线 `r2 → 18.5.0.2`，官方 `18.5.1 + r1 → 18.5.1.1`。
`VERSION_ID`、CPE、RAUC manifest 与镜像名一致，官方基线仍单独记录并用于克隆官方标签。
四段排序已用 Supervisor 2026.12.0 的 AwesomeVersion 25.8.0 检查；r1 完整镜像已发布，实机 OTA 仍待验收。
dev 镜像维持 `<主版本>.<次版本>.dev<run_id><attempt>`，不生成 OTA 索引。

Valhall kbase 驱动编译为树外模块（`valhall_kbase.ko`）而不是内建在内核里。驱动在初始化
显卡时要读取 Mali CSF 固件，模块自带一份 `mali_csffw.h`（`CONFIG_MALI_CSF_INCLUDE_FW`），
根文件系统里的 `mali_csffw.bin`（由 `BR2_PACKAGE_LINUX_FIRMWARE_ARM_MALI_CSF` 安装）
作为后备。HAOS 没有 initramfs：内建时驱动在根文件系统挂载之前就初始化，读不到固件，
之后也不会重试，GPU 一直处于未初始化状态。编译为模块后，由 udev 在根文件系统
挂载之后加载。两个工作流会检查该模块确实被编译并安装进了镜像。
kbase 与主线 Panthor 都匹配 `&gpu` 设备树节点，同一块 GPU 只能绑定一个驱动，
因此启用 kbase 时 Panthor 关闭（`# CONFIG_DRM_PANTHOR is not set`）。

## 刷写（步骤未按文档逐条执行）

> 系统已在实机上从 eMMC 启动。但下面的步骤是根据镜像布局配置（`partition-spl-spl.cfg`、
> `image-spl-spl.cfg`、`meta`）推导的，**没有按文档逐条执行过**。首次刷写前请先阅读
> 文末的「验证状态与已知限制」。

1. 从同一历史或版本化 Release 下载 `haos_rock5b-<版本>.img.xz`、`haos_rock5b-<版本>.raucb`、
   `SHA256SUMS.rock5b` 和 `build-info.txt`；stable 还需下载 `rock5b-ota.json`，
   放在同一目录后核对全部校验值。
   若从滚动渠道下载，使用 Release 说明中同一次 run/attempt 的四个精确名称，
   并将下面的清单名及刷写镜像名替换为对应的唯一名称：

   ```bash
   sha256sum -c SHA256SUMS.rock5b
   ```

2. 把镜像写入整块介质（SD 卡、eMMC 或 U 盘）。引导程序位于镜像偏移 32 KiB 处，
   所以必须写整块盘，不能只写入某个分区。下面的 `/dev/sdX` 要替换为实际设备：

   ```bash
   xz -dc haos_rock5b-<版本>.img.xz | sudo dd of=/dev/sdX bs=4M conv=fsync status=progress
   ```

3. 把介质接到 Rock 5B，接上网线，上电。
4. 首次启动时系统会完成初始化，之后访问 `http://homeassistant.local:8123` 或
   `http://homeassistant:8123`。

从 SD 卡还是 eMMC 启动取决于 Rock 5B 的启动介质优先级，请以 Radxa 官方文档为准。

排查启动问题和在板子上执行验证命令都要通过串口控制台进行，连接和输入方法见下一节。

## 控制台与日志复查（2026-12-09）

r2 的 `ha-cli@tty1` 持续 auto-restart，复查时 `NRestarts=3275`；启动器
`/usr/sbin/haos-cli` 为 0644，根挂载没有 noexec，缺执行位是明确故障。
r3 仅将源码权限恢复为 0755，脚本内容不变。full CI 检查源码和最终 rootfs 启动器
可执行且内容一致；缺文件、0644、内容漂移及源码缺执行位均有实际门禁负对照。
`systemctl --failed` 会遗漏 auto-restart，须同时核对 unit 状态和重试计数。
没有改板端权限、清日志、停止服务或重启；新镜像还须验证控制台与计数不再持续增长。

Supervisor healthy/supported 为 true，额外安装错误来自重复安装已存在的加载项。
两路 HDMI disconnected，HDMI 音频错误与无连接端点相符；模拟声卡已有播放/录音端点，
但实际播放/录音未测试。无蓝牙适配器，BlueZ 按条件跳过，不据此修改驱动。
当前 GPT 校验无错，RTC/NTP 同步；启动探测日志不作为重新分区或修时钟的依据。

## 宿主 OTA（r3 已装板，r4 ELD 限速待构建）

实机当前为 `r3`（`18.5.0.3`），已完成断电冷启动复核；`rock5b-port` 的发行修订为
`r4`（`18.5.0.4`），不覆盖旧版本。本轮只包含 ELD 提示限速；r3 的 AV1、OTA 和
控制台修复历史见下文。正式发行不含并行独立管理器；r3 与管理器另在 `rock5b-manager`
分支走 dev 构建。`version.home-assistant.io/stable.json` 没有 `rock5b` 板型只会让
Supervisor 的官方 OS 索引报 `No OS updates`，宿主 OTA 由本分支本地服务与
`rock5b-ota.json` 驱动，不读取该索引。HA 界面 OS 升级按钮、`ha os update` 和
Supervisor `POST /os/update` 共用的 OS 下载路径只允许本 fork 的 Rock 5B 正式镜像。
r2 实机曾确认宿主服务、只读挂载与 Supervisor 接管日志，但 `/version` 返回 503：
目标 jq 未启用 Oniguruma，版本校验使用的 `test/match` 不可用，定时检查服务因此失败。
Core/Supervisor 仍健康；该阶段未执行真实 HA 按钮或安装。

修复在 `rock5b_defconfig` 启用 `BR2_PACKAGE_ONIGURUMA=y`，不削弱版本或签名校验。
固定 Buildroot `5c344b37` 的真实配置/规则已确认目标 `JQ_DEPENDENCIES` 包含 oniguruma、
`JQ_CONF_OPTS=--with-oniguruma`；host-jq 不参与宿主运行，仍可不带正则库。
CI 同时检查最终配置以及目标 jq/libjq 的 libonig ELF 依赖、匹配 SONAME 的非空库与链接。
回归运行真实门禁，包含缺 jq、缺依赖、断库链接、非 ELF 库及直接/间接依赖正对照。
加入 AV1/FFmpeg 解码回归后，管理器分支全仓含管理器测试共 472 项通过（3 项跳过）；
计数随并行改动增长，以实际运行结果为准。真实配置通过实际工作流门禁，
删去 Oniguruma 的负对照被拒绝。
r3 已完成断电冷启动复核：jq 正则恢复、`/version` 返回 200、`haos-rock5b-update` ready、
槽位 mark-good 均通过；r4 尚未构建装板，不能把源码补丁当作板端修复。
r3 正式完整镜像已完成构建、签名和发布并经授权装板；r4 的构建、签名和发布结果以对应 CI 为准，
板端安装/重启仍需另行授权；管理器分支的 dev 镜像经 `rock5b-manager-build` 构建，已于 2026-12-23 在 B 槽安装并初步验证自动初始化、HTTP 登录、诊断和 Supervisor 重启，其余管理器维护操作仍未在板端验证。
新镜像仍须区分网络失败与依赖故障并复验 OTA。

Core、Supervisor、官方插件的版本索引和容器镜像保持官方来源，加载项仍通过其仓库更新。
`qemuarm-64` 是 Supervisor 的 Core 镜像机型，不是宿主板名 `rock5b`。官方 Supervisor
2026.12.0 没有受支持的宿主索引覆盖配置；本分支使用**非官方持久化启动扩展**，不是
官方配置选项，也不是自建 Supervisor 镜像：

- 板级 `haos-supervisor` 保留官方 18.5 的拉取、恢复和启动逻辑，每次创建容器时只读挂载
  `haos-rock5b-update` 目录和启动入口；已有容器缺少挂载时重建。官方镜像更新后重新应用。
- `bootstrap.py` 在 Supervisor 初始化前安装 `runtime.py`。OS 版本属性只读取本地服务结果，
  官方 `hassos-upgrade` 和缓存 `ota` 不再控制本板；正常 OS 下载入口始终使用固定本地服务。
  不代理完整官方索引，因此本地服务故障不会改写或阻断其他组件的官方更新来源。
- 宿主 `haos-rock5b-ota.service` 使用 Buildroot 固定版本的 Python 3 标准库，仅监听
  `/run/supervisor/rock5b-ota.sock`，生产 socket 为 root 所有、权限 `0600`，校验 Unix peer UID。
  Supervisor 通过已有 `/run/os` 挂载访问，固定 `UnixConnector` 且禁用代理环境；不监听 TCP，
  避免桥接加载项以 `NET_RAW` 冒充宿主并替换 bundle/SHA 响应。拥有宿主 root、Docker
  或此挂载的加载项已经具备宿主控制权，不在这条隔离保证内。r2 已确认服务启动与 socket 权限；服务失败
  只拒绝 OS 更新，不回退到网络、官方 bundle 或陈旧状态。
- `/version` 重新检查本 fork 正式发行，不使用陈旧缓存；无候选时不显示新 OS 更新。
  `/ota/版本/haos_rock5b-版本.raucb` 先完整下载并验证，再提供原始二进制，不重定向。
  Supervisor 还复核传输长度/SHA256，并在 RAUC 安装前再次检查槽位健康。
- 独立工具与正常 OS 安装共用 `/run/supervisor/rock5b-update.lock`。正常入口持锁到
  Supervisor 的安装任务结束，已有待重启更新时拒绝覆盖；成功仍由用户明确重启。
  `prepare VERSION` 和 `ready` 仅为本地服务校验入口，不安装或重启。
- 启动检查安装函数的签名及已审查 AST 契约。官方稳定版 2026.12.0 的相关函数已与固定
  源码对照；若后续 Supervisor 改变安装契约，拒绝无保护启动，须审核扩展后恢复。
  这一保守门禁会影响不兼容版本的 Supervisor 可用性，不能承诺所有未来版本自动兼容。
- HA 的 OS 发布说明链接仍由 Core 指向官方发布页，不等同于 bundle 下载来源，四段
  社区版本未必有对应的官方说明页面。

运行 `48059357449` 已发布 `rock5b-18.5-r1`（`18.5.0.1`，overlay `1a44384`）。
已核对五个资产、构建信息、OTA 索引及 SHA256 清单与 GitHub 资产摘要一致；记录的签名证书
指纹与实机已信任的正式证书一致。未下载完整 bundle 独立验签，也未执行实机 OTA/回滚。
r1 不包含正常入口接管或本轮媒体修复，不能作为新版验收结果。

宿主工具 `haos-rock5b-update` 从本 fork 的 GitHub Releases API 分页读取候选，只接受非草稿、
非预发行、五个资产均已上传的 `rock5b-<官方版本>-r<修订号>`。按四段数字排序，不使用
GitHub 的 latest、发布日期、dev 或历史滚动标签。旧 Release/资产不删除、不修改。
索引只引用该固定版本 Release 内的 bundle 名称，不接受任意下载地址。

- 启动后 15–30 分钟检查一次，之后约每 6 小时加随机延迟检查；timer **不安装、不重启**。
- 成功检查保存到宿主 `/mnt/data/rock5b-update/status.json`；网络/索引失败保留上次成功检查的
  时间和结果，错误写入 journal，不能把陈旧缓存视为刚刚检查成功。
- 最低入口目前为 `18.5`（包含旧 `18.5.dev...`）。只允许当前同一 HAOS 大版本内升版，
  不降级、不重装当前版本；跨大版本需另行审核中转路径，不会自动升级。
- 显式安装会重新读取 Release/索引，要求输入目标版本确认，然后检查大小、SHA256、现有
  keyring 信任链以及签名 manifest 的 compatible/版本/verity 格式，再交给已有 RAUC 安装。
  不改变 `haos-rock5b` 或既有正式密钥。索引及 SHA256 不是签名的替代品。
- HTTPS 初始连接和重定向均验证证书、不允许降级到 HTTP；数据只下载到本次私有临时目录。
  RAUC 忙碌、槽位未 mark-good 或已有待重启更新时拒绝重复安装；成功后只提示手动重启。
  U-Boot 的 `good` 只表示还有启动次数，工具另外读取当前槽 `BOOT_A_LEFT` 或 `BOOT_B_LEFT`，
  必须恢复到完整的 `3` 次才允许安装，避免首次试启动覆盖旧回退槽。
- kernel/rootfs 沿用 A/B；boot、DTB、SPL 是共享区域，**不能承诺所有故障都能自动回滚**。
  mark-good 不是媒体硬件验收，也不是断电恢复测试。

以下命令需在新镜像的 **宿主 root 控制台**执行，不是在 Core 或加载项容器中执行：

```bash
haos-rock5b-update check
haos-rock5b-update status
systemctl list-timers haos-rock5b-update.timer
journalctl -u haos-rock5b-update.service
```

先完成备份和实机只读核查，再执行写入操作（版本号换成实际发布版本）：

```bash
haos-rock5b-update install 18.5.0.2
# 安装成功后，由用户确认重启
ha host reboot
```

r1 没有正常入口接管，不能从其旧 HA OS 按钮自举发现 r2；首次可用 r1 已有的
`haos-rock5b-update` 安装新正式包。更旧镜像若无工具，只有已信任当前正式证书且
compatible 匹配时才可手动下载、验签并 `rauc install <本地签名包>`；否则刷入新完整
镜像，不得跳过验签。这里没有执行板端安装、重启或密钥迁移。

r2 的 jq 正则故障同样阻断正常入口与独立工具，不能依赖它自行发现 r3。
首次迁移需先备份并核查槽位 mark-good、无待重启更新及 RAUC 空闲；新正式 r3 包发布后，
仅在既有 keyring 验签、大小/SHA256、最低版本、compatible/版本/verity 均核验通过时，
才可经用户授权用宿主 RAUC 手工安装一次。安装后由用户确认重启，复验 jq 正则、
`haos-rock5b-update check`、Unix socket `/version`、Supervisor 与检查定时器。
不补写只读根文件系统，不只复制 libonig 到旧 jq，也不删除 failed 状态来冒充修复；
kernel/rootfs 是 A/B，boot/DTB/SPL 共享，不能承诺整盘回滚。

宿主只读诊断：

```bash
systemctl status haos-rock5b-ota.service
journalctl -u haos-rock5b-ota.service
curl --unix-socket /run/supervisor/rock5b-ota.sock -f http://rock5b-ota/version
docker inspect --format '{{range .Mounts}}{{.Destination}} {{.RW}}{{println}}{{end}}' hassio_supervisor
ha os info
```

验证挂载只读、OS 版本来自本 fork，官方 Core/Supervisor/加载项更新仍正常。只有备份和
写入授权完成后才测试 HA 按钮或 `ha os update --version 18.5.0.2`，不能把它当只读命令。
仍需实测首次接入、三个正常入口、Supervisor 更新后挂载保留、服务故障/旧官方缓存拒绝
下载、最低版本限制、重复安装、重启后 mark-good、失败回退及共享 boot/SPL 断电恢复；
本地契约测试不能替代真实容器、浏览器和开发板验收。

## 连接开发板调试

系统默认没有开放 SSH（实机上 22、22222 和 443 端口都未开放），调试只能使用串口控制台。
下面的做法于 2026-12-07 在一台 Linux 电脑上实测可用，2026-12-08 遇到的问题记录在本节末尾。

### 连接串口

1. **硬件**：USB 转 TTL 串口线（CH341 芯片，USB 编号 `1a86:7523`），接到 Rock 5B 的调试
   串口，接线方法以 Radxa 官方文档为准。控制台是 `ttyS2`，波特率 1500000，8 个数据位、
   无校验、1 个停止位（见 `cmdline.txt`）。
2. **设备名**：串口线插入后出现 `/dev/ttyUSB0`。`ls -l /dev/serial/by-id/` 列出的路径不会
   因为插拔而变化，本例为 `usb-1a86_USB_Serial-if00-port0`。
3. **权限**：设备属于 `root` 用户和 `dialout` 组，其他用户读写时会报 `Permission denied`。
   需要由有 sudo 权限的人执行下面两条中的一条，没有 sudo 的工具要请使用者操作：

   ```bash
   sudo setfacl -m u:$USER:rw /dev/ttyUSB0   # 临时授权，串口线重新插入或电脑重启后失效
   sudo usermod -aG dialout $USER            # 永久加入用户组，重新登录后生效
   ```

4. **设置波特率**：

   ```bash
   stty -F /dev/ttyUSB0 1500000 raw -echo clocal -crtscts
   ```

   串口线重新插入或电脑重启后，这个设置会丢失，设备回到 9600 波特率，此时读到的是乱码或
   成串的空行。
5. **登录**：出现 `homeassistant login:` 后输入 `root` 并回车，提示 `Password:` 时直接回车
   （密码为空）。登录成功后显示 `Welcome to Home Assistant`，提示符为 `#`。

### 用脚本向控制台输入命令

串口的速率很高，一次写入一整行会丢字符。要先单独发一个回车，再逐个字符发送，每个字符
之间间隔约 0.1 秒，并且一次只发送一条命令。板子繁忙时间隔要加到约 0.3 秒。

先在电脑上启动一个后台进程，把串口收到的内容持续写入日志：

```bash
stdbuf -o0 cat /dev/ttyUSB0 | stdbuf -o0 tr -d '\r' >> /tmp/rk5b-raw.log &
```

下面的脚本 `/tmp/rk5b-run.sh` 按上述方式发送一条命令，并打印这次命令返回的内容：

```bash
#!/bin/bash
# usage: rk5b-run.sh 'shell command' [seconds to wait]
set -u
PORT=/dev/ttyUSB0
LOG=/tmp/rk5b-raw.log
WAIT="${2:-5}"

exec 3<>"${PORT}" || { echo "OPEN FAILED"; exit 1; }
off=$(stat -c %s "${LOG}")
# 这一连串字符的第一个有时会丢失，所以先单独发一个回车，稍等后再输入命令。
printf '\r' >&3
sleep 1
for ((i = 0; i < ${#1}; i++)); do
    printf '%s' "${1:$i:1}" >&3
    sleep 0.1
done
printf '\r' >&3
exec 3>&-
sleep "${WAIT}"
tail -c "+$((off + 1))" "${LOG}" | tr -d '\r' | sed 's/\x1b\[[0-9;]*m//g'
```

用法：`/tmp/rk5b-run.sh 'ls -l /dev/dri' 5`，第二个参数是等待输出的秒数。使用时注意：

- 脚本只等待指定的时间。耗时长的命令要让它在板子的后台运行，并把输出写到日志文件，
  之后用 `tail` 分次查看：

  ```
  <命令> > /mnt/data/test.log 2>&1 &
  ```

- 脚本和日志都放在电脑的 `/tmp` 下，电脑重启后需要按上面的内容重新建立。
- 不要通过串口导出大的日志：实测导出一份 28 MB 的日志用了几分钟，其间之后发送的命令
  的输出都被淹没了。需要从板子取回的小文件，用 `base64` 编码后从串口读出。

### 板子上的环境

- 以 `root` 身份登录，密码为空。已实测的旧镜像使用精简 BusyBox，没有 `gzip` 和 Python；
  r2 实机已有 Buildroot Python 3.12.15，宿主 OTA 服务已启动。BusyBox `grep`
  会把含有二进制内容的日志当作二进制文件。
- `/tmp` 是容量很小的内存文件系统，文件放在 `/mnt/data` 下。
- 板子上安装了 Docker，可以在容器里运行测试程序。

### 传输文件

从电脑向板子传输文件时，在电脑上文件所在的目录中启动 HTTP 服务：

```bash
python3 -m http.server 8765 --bind 0.0.0.0
```

然后在板子上下载（`<电脑IP>` 是电脑在局域网中的地址）：

```
cd /mnt/data && curl -sf -m 60 -O http://<电脑IP>:8765/<文件名>
```

下载速度约为每秒 100–300 KB，不支持断点续传，传输中断后要重新下载。用完后在电脑上
按 Ctrl+C 停止服务。

### 在容器里安装软件

- 板子可以拉取 Docker Hub 上的公共镜像。
- 容器里用 `apt` 安装软件时，默认的 `deb.debian.org` 会长时间没有响应（实测超过 3 分钟），
  要先换成国内镜像：

  ```
  sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|' /etc/apt/sources.list.d/debian.sources
  ```

- `pip` 安装时加上参数 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。

### 串口出现问题时

| 现象 | 原因 | 处理方法 |
|------|------|----------|
| `/dev/ttyUSB0: Permission denied` | 当前用户没有串口的读写权限 | 按「连接串口」第 3 步授权 |
| 读到乱码，或不停地收到空行 | 波特率不是 1500000 | 按「连接串口」第 4 步重新设置 |
| 输入的命令缺少字符，或登录时出现 `Login incorrect` | 输入过快，或一次发送的内容太多 | 用上面的脚本逐字符发送，一次只发一条命令 |
| 回车后收不到任何数据 | 波特率不对、串口线接触不良，或板子没有正常运行 | 按下面的顺序检查 |
| 串口不停地输出错误日志 | 镜像不含 HDMI 音频日志限速的修复 | 见文末「已知限制」，更换镜像 |

串口没有输出时，按下面的顺序检查：

1. 波特率是否为 1500000。
2. 板子是否正常运行（`<板子IP>` 是板子通过 DHCP 获得的地址）：

   ```bash
   ping <板子IP>
   curl -s -o /dev/null -w '%{http_code}\n' http://<板子IP>:4357/
   ```

   能 ping 通，并且第二条命令输出 `200`，说明 Home Assistant 的 Supervisor 正在运行。
3. 电脑这一侧的串口线：

   ```bash
   ls -l /dev/ttyUSB0
   journalctl -k | grep -i ch341
   ```

   设备不存在时重新插拔串口线。日志中出现 `ch341-uart converter now disconnected`
   表示串口线中途断开过，重新连接后要再次设置波特率和权限。
4. 以上都正常，但回车后仍然收不到任何数据：多数情况是串口线接触不良，重新插紧或更换
   串口线。仍然不通时，把要在板子上执行的命令交给使用者，由使用者执行后提供输出。

**2026-12-08 的情况**：板子刷入了镜像 `haos_rock5b-18.5.dev478572833020001` 后，网络正常
（能 ping 通，4357 端口返回 `200`），但串口在回车后收不到任何数据，电脑的内核日志里有
串口线断开的记录。当时无法通过串口检查，之后使用者在串口控制台上执行了检查命令，
结果见「已在实机上确认」。

## 签名密钥

`.raucb` 升级包由 RAUC 签名，系统只接受与内置证书匹配的密钥签出的升级包。

- `full` 流程需要 `RAUC_CERTIFICATE`（证书）和 `RAUC_PRIVATE_KEY`（私钥），但普通
  `build` job 只有读仓库权限，只接收证书。`prepare-rauc-signing.sh --certificate-only`
  检查证书剩余有效期不少于 760 天，拒绝构建树里出现 `key.pem`（含符号链接）。
- `prepare-rock5b-unsigned-build.py` 在组装的上游树中禁用缺私钥时自动生成临时密钥的路径，
  移除普通 genimage 的签名输出。接口漂移则失败，不能静默退回临时签名。
  板级 hook 导出 manifest、hook、SPL/boot/kernel/rootfs 及公共 keyring/intermediate。
  延迟签名变量在 builder 的 sudo 切换用户之后、make 命令前设置，避免被环境重置丢弃。
- 独立 `sign-and-publish` job 使用新 runner 与发行版 RAUC，不启动特权 builder，也不执行
  构建产物里的工具或 hook。私钥仅提供给签名 step，在唯一临时目录校验配对后使用，
  随即 unset 环境变量，退出时删除临时目录。载荷和 manifest 必须符合 Rock 5B 策略；
  签名证书须被构建 keyring 信任，生成的 verity bundle 分别以签名证书和构建 keyring 验签。
  任一检查失败均不进入发布；版本化 stable Release 公开镜像、签名包、构建信息、校验清单和
  `rock5b-ota.json` 五项资产，不含私钥或待签名载荷；其他渠道的资产命名见「发布」。
- 此隔离减少私钥暴露面，但签名任务仍须信任已审核的工作流和本次构建代码；不是对恶意
  仓库代码的隔离沙箱。正式 r1 已由真实 GitHub Actions 运行该流程并发布；r2 已刷入并
  完成下述短流验收，r3 已构建发布并装板完成冷启动复核；实机 OTA 升级/回滚尚未验收。
  r2/r3 完整发行资产或 bundle 验签未在本次独立核对。
- **私钥必须妥善保管，且不能重新生成**：已安装的系统只信任当前证书；换密钥后，
  旧系统将无法通过在线升级安装新镜像，只能重新刷写。
- 私钥只存在于仓库之外的安全位置和 GitHub Secret 中，**不得提交到仓库，也不要
  贴到聊天或日志里**。当前证书的指纹记录在 `build-info.txt` 中。
- 自己的 fork 如果要构建 `full` 阶段，需要自行添加这两个 Secret，并修改
  `rock5b-stable-release.yml` 中的仓库名判断和被调用工作流的路径。

## 维护

### 更新内核补丁系列

按 [patches/linux/README](patches/linux/README) 中的步骤，整体替换上游
`rk3588-fwport-*.patch`，不要混用两次导出；保留本移植自己的 `rock5b-*.patch`，
并重新核对新增 RGA 回移与新系列的适用性。替换后：

1. 重新核对该系列新增的 Kconfig 符号，更新 `kernel.config`。
2. 在 `.github/workflows/rock5b-kernel-verify.yml` 中更新 `KVER`（如有变化）。
3. 运行单元测试，推送后查看 `rock5b-kernel-verify` 的结果。

### 跟进官方 HAOS 版本

- stable 通道不再定时自动构建；需要发布时手动运行 `rock5b-stable-release`（`upstream_ref`
  留空表示最新正式版），或提交带 `[release:stable] [upstream:N.N[.N]]` 的更改触发。
  解析器要求官方版本主版本与板级 `ROCK5B_UPSTREAM_MAJOR`（当前 `19`）一致，否则拒绝构建。
- dev 通道基于固定版本：需要跟进时，修改 `rock5b-image-build.yml` 中 dev 通道的
  默认上游版本，修改 `rock5b_defconfig` 中的内核和 U-Boot 版本使其与官方对应版本
  一致，并同步 `rock5b-kernel-verify.yml` 中的 `KVER`。
- 官方换了内核大版本时，需要先移植补丁系列（见上一小节）。

### 19.x stable 发布检查清单

1. **分支与元数据**：确认在 `rock5b-19` 分支，`meta` 中 `ROCK5B_REVISION` 为新官方基线
   的 `1`（同基线修正才递增）、`ROCK5B_OTA_MIN_VERSION=19.0`、
   `ROCK5B_UPSTREAM_MAJOR=19`；跨主版本（如 20.x）不能复用本分支。
2. **上游基线**：官方 Release 已发布且不是 draft/prerelease；`rock5b_defconfig` 与
   `rock5b-kernel-verify.yml` 的内核版本一致，补丁能应用到该系列内核。
3. **本地回归**：运行 `python3 -m unittest discover -s .github/tests -v`，并检查
   workflow YAML 语法和脚本差异；本地通过不能替代完整构建和实机验证。
4. **触发 stable full**：确认仓库 Secret `RAUC_CERTIFICATE`、`RAUC_PRIVATE_KEY` 存在，
   再手动触发 `rock5b-stable-release` 或 `rock5b-image-build`（`channel=stable`、
   `stage=full`、`upstream_ref=<官方标签>`）；完整构建需要数小时，执行前先确认。
5. **核对构建与发布**：构建成功后确认版本化 Release `rock5b-<上游版本>-r<修订号>`、
   滚动 `rock5b-stable` 与历史标签均已生成；五个资产（`.img.xz`、`.raucb`、
   `SHA256SUMS.rock5b`、`build-info.txt`、`rock5b-ota.json`）齐全且校验通过。
6. **核对元数据**：`build-info.txt` 记录的 overlay 提交、上游基线、内核 `6.18.71`、
   U-Boot 版本和证书指纹正确；`rock5b-ota.json` 的版本、基线、最低升级版本和 bundle
   哈希与资产一致；版本化 Release 非 prerelease，历史/滚动资产未被覆盖。
7. **实机验收**：18.5 设备需刷机或经管理器 URL OTA 手动升级到 19.x（OTA 主版本门控会
   阻止自动跨版本升级）；检查 A/B 槽启动、mark-good、回滚、网络、媒体/NPU/GPU、风扇、
   Core/Supervisor 与管理器，然后更新 README/AGENTS 的验证状态。未实测的内容不要写成
   已验证。

### 升级软件包版本

修改 `package/<名称>/<名称>.mk` 中的 `*_VERSION` 和同目录的 `.hash` 文件。
修改后用 `[stage:kernel]` 或 `[stage:full]` 触发构建，确认包能编译通过。

### 修改后的检查清单

1. 本地运行 `python3 -m unittest discover -s .github/tests -v`，全部通过。
2. 推送后 `rock5b-kernel-verify` 通过（补丁能应用、关键符号生效、内核和设备树能编译）。
3. 涉及镜像内容时，用 `[stage:full]` 触发构建，确认 `rock5b-image-build` 通过，
   并核对 `build-info.txt` 中的提交号和证书指纹。
4. 上述只说明代码能编译。涉及启动、硬件驱动的改动，还需要在实机上验证。

## 验证状态与已知限制

### 已由 CI 验证

- **19.0 stable r1 已验证**：`rock5b-19` 分支的 `rock5b-19.0-r1`（`19.0.0.1`）由 CI
  `53324634363` 完成构建、签名与发布，并经 RAUC 装板验收（见下文「19.0 正式版
  r1 构建与板端验收」）；后续版本仍以对应 CI 与实机记录为准。
- 既有 `92c40b4` 的 kernel 运行 `47966602586` 和 full 运行 `47966602564` 均成功，
  验证了 109 个上游补丁及当时的 ASoC 补丁，编译了内核、设备树及全部模块；
  完整镜像包含 `rknpu.ko` 和 `panthor.ko`，此前单模块编译的 Panthor 链接问题已修复。
- 后续 dev/full 运行 `48035410700` 已产出媒体基线镜像，包含固定 FFmpeg/MPP、RGA 1.3.13
  定向回移和当时的媒体审计；其宿主实测结果见下文。
- 正式运行 `48059357449` 已发布 `18.5.0.1`（overlay `1a44384`），五个资产、构建信息、
  OTA 索引及摘要核对一致。签名证书指纹记入构建信息，未独立下载完整 bundle 验签。
- 上述旧运行不包含 FFmpeg 生命周期、VEPU2 JPEG 和 RGA2 预检修复。后续修复包含于
  r2；tempio 构建预检修正提交为 `964df5b`，触发正式 full 运行 `48274380085`。
  已重新核对该运行终态 success，并在使用者刷入的 r2 上完成下述实机复验；本次未独立
  重新核对完整发行资产或 bundle 验签。r3 正式 full 已构建发布并装板；r4 正式 full
  构建终态以 CI 为准。管理器外挂在 `rock5b-manager` 分支，由 `rock5b-manager-build`
  触发 dev full 构建；管理器后续已由 `rock5b-manager` / `rock5b-dev-19` 多轮 CI 构建并在板端验证，见下文「验证状态」。

### 已在实机上确认

2026-12-07 在 Rock 5B 上通过串口控制台检查了提交 `efcd3a5` 构建的 dev 镜像
（运行编号 `47650467426`，版本 `18.5.dev476504674260001`，从 eMMC 的 A 槽位启动），
确认了以下各项：

- 系统从 eMMC 启动到登录提示符，eMMC 以 HS400 模式工作。
- 2.5GbE 网卡 `enP4p65s0` 完成初始化，链路速率为 2.5Gbps/Full，通过 DHCP 获取地址，
  可以访问外网。
- `ha core info` 返回 Core 版本 `2026.12.0`，机型 `qemuarm-64`，状态为已启动。
- `rknpu.ko` 被自动加载，内核日志显示 NPU 的三个核心已识别。**2026-12-07 这次检查**只确认
  驱动加载，没有运行模型；之后的 Frigate 推理结果见下文。
- 内核日志显示视频编解码、RGA、AV1 解码、IEP2 和音频编解码器的驱动完成了初始化，
  `/dev/mpp_service`、`/dev/rga`、`/dev/dma_heap` 下的设备节点都已创建。
  **2026-12-07 这次检查没有测试实际编解码或 RGA 处理**，不代表之后的测试状态。
- 风扇会随温度调速，也会随手动设定的档位转动（由使用者在板子旁观察确认）：
  - 温度升高时，SoC 从 60 °C 升到 66 °C，PWM 值从 120 升到 240（满值 255）；温度回落到
    55 °C 以下后，PWM 值回到 0，输出关闭。
  - 空载时 SoC 温度约 49–51 °C，档位为 0、PWM 值为 0。
  - 手动设定为最高档（PWM 255）和最低档（PWM 120）时，风扇都会转动。手动设定的方法见下文
    「风扇与温控」。
  风扇是两线风扇，没有转速信号，读不到转速。

2026-12-08 在刷入了镜像 `haos_rock5b-18.5.dev478572833020001`（运行编号 `47857283302`）的
板子上检查了这个镜像。命令由使用者在串口控制台上执行，输出由使用者提供。确认了以下各项：

- GPU 驱动 `panthor` 在启动时自动加载，它依赖的 `gpu_sched`、`drm_gpuvm`、`drm_exec` 和
  `drm_shmem_helper` 四个模块也都已加载。
- 内核日志显示 GPU 的固件加载成功，驱动在启动约 4.3 秒时完成初始化，没有固件加载失败的
  记录。此前镜像中「GPU 没有初始化」的问题由此确认已经解决。
  以上只说明驱动加载成功，在板子上用 GPU 渲染还没有测试。
- 没接显示器时，内核日志中 `ASoC error` 的条数是 10。修复前的镜像每秒增加约一千条，
  所以日志限速的修复生效。
- 网卡驱动的日志中不再有固件加载失败的记录，链路速率为 2.5Gbps/Full。

### 正式 r2 实机复验（2026-12-09）

串口 `/dev/ttyUSB0`、1500000/8N1，宿主版本 `18.5.0.2`、内核 `6.18.58-haos`，
从 eMMC A 槽启动且 mark-good，`BOOT_A_LEFT=3`。eMMC HS400 enhanced strobe；网卡
2.5Gbps/Full；Core `2026.12.1`、Supervisor `2026.12.0`，healthy/supported 均为 true。
Panthor 固件及 NPU 三核自动初始化；NPU 节点已直接通过 sysfs 核对，不依赖编号排除法。
本次未运行 NPU 模型、GPU 渲染或人工确认风扇转动。

宿主 FFmpeg 测试仅使用 `/usr/bin/ffmpeg`，不使用容器版本：

- 1080p、2560×1440、3840×2160 各自 H.264/HEVC 硬编和硬解：12 条链路。
- H26x 输入 × H26x 输出 × 三组实际缩放（1080p→720p、2K→1080p、4K→2K）：12 条。
- 强制 RGA3 core0/core1、RGA2 core0 各一条；MJPEG 640×480 一条。
- 合计 28 条硬件链路、72 项检查通过，每项 180 帧；核对进程/库、MPP/RGA FD/会话、
  输出格式/尺寸/帧数与完整软件解码。初次脚本将可选 MPP client 初始化提示误判为失败，
  原日志保留；复验仅允许已确认的 client 1/3/12/13/18 提示，其他错误不忽略。
- 此前内存池告警、MJPEG 失败及强制 RGA2 映射 EIO 在本次短流中未复现。RGA2 staging
  attempt/success=360/360、failure=0，结束后 active counters 为 0，仍有 CPU 复制。

四个 Chromium 公开样本均固定提交 `86a73f2bf8d3b2bba7d481710639e0a070b339c6`，下载后
用宿主开发机 ffprobe 复核，并在板端校验 SHA256。下表帧数为单项实际处理帧数：

| 编码 | 公开源 | 输入 | 帧数 | 原生硬解及像素参考 |
|------|--------|------|------|--------------------|
| VP9 Profile 0 / 8bit | [test-25fps.vp9](https://raw.githubusercontent.com/chromium/chromium/86a73f2bf8d3b2bba7d481710639e0a070b339c6/media/test/data/test-25fps.vp9) | 320×240，25fps | 180 | NV12，180/180 帧匹配 |
| VP9 Profile 2 / 10bit | [test-25fps.vp9_2](https://raw.githubusercontent.com/chromium/chromium/86a73f2bf8d3b2bba7d481710639e0a070b339c6/media/test/data/test-25fps.vp9_2) | 320×240，25fps | 180 | NV15，180/180 帧匹配 |
| AV1 Main / 8bit | [test-25fps.av1.ivf](https://raw.githubusercontent.com/chromium/chromium/86a73f2bf8d3b2bba7d481710639e0a070b339c6/media/test/data/test-25fps.av1.ivf) | 320×240，25fps | 180 | NV12，180/180 帧匹配 |
| AV1 Main / 10bit | [bear-av1-320x180-10bit.mp4](https://raw.githubusercontent.com/chromium/chromium/86a73f2bf8d3b2bba7d481710639e0a070b339c6/media/test/data/bear-av1-320x180-10bit.mp4) | 320×180，30000/1001fps | 82 | NV15，82/82 帧匹配 |

每个样本独立执行原生 DRM 硬解、hwdownload 后保持位深的像素比较、RGA 缩放到
160×120 NV12 并 H.264 硬编，再复核输出并软件解码；合计 12 条硬件链路、32 项检查通过。
像素比较将 NV12/NV15 转为 yuv420p/yuv420p10le，逐帧大小与 MD5 均匹配独立软件参考。
RGA 转码输出为 8bit，不能称为保持 10bit；没有测试 P010、AFBC、高分辨率 10bit 或长稳。

初次将 AV1 10bit 的 82 帧 MP4 循环到 180 帧，虽输出完整且退出码为 0，但出现
`mpp_buf_slot_get_prop: Assertion slot->status.has_frame failed`，不判为健康通过；单次
82 原始帧复验无断言且像素全部匹配。实机日志尚无调用栈，不将单次通过外推到循环路径。
1080p AV1 10bit Jellyfin 样本两次下载中断，未拿残缺文件测试。

r3 工作区新增固定 MPP 的 `0002-av1d-fix-reference-lifetime-after-reset.patch`：解除引用后
使每条记录的槽位索引失效，只在共享计数归零时释放资源；reset 清理参考有效性和半帧状态，
保留拥有的 MppFrame 与序列头。必需参考在分配输出和设置 HAL 输入标记前验证，KEY/INTRA_ONLY
不读取旧参考，错误路径清理输入标记，保留通用 slot 断言。
另新增固定 FFmpeg 的 `0002-rkmppdec-fix-drain-and-eos-lifetime.patch`：真实 EOS 结束、末帧
仅返回一次、丢弃帧继续 drain、有限背压与错误传播，以及 flush/close 释放 pending packet
并清理时间戳。该边界修复不是已证明的实机断言直接根因。

MPP 36 项与 FFmpeg 解码 3 项专项通过，真实完整函数及固定 public wrappers 经 ASan/UBSan
执行，原源码负对照会失败。完整固定源码的两组 0001/0002 系列以 git/patch 零 fuzz/offset
应用，生产媒体审计正对照通过，撤去任一 0002 均被拒绝；本次正式发行树 219 项通过，
无失败或跳过，不混用并行管理器分支的回归计数（管理器分支全仓 472 项另见上文）。
OBU 解析、当前帧分配、语法打包及 MPP/格式边界含替身，不能当作硬件解码验证；
r3 已构建装板，但 r2 的循环断言仍待以下实机复验闭环。

新镜像验收至少包含同一样本单次 82 帧、有限循环自然结束 164 帧、循环到 180 帧提前
结束、独立进程重复解码及关键帧 seek/reset；以 `fast_parse=0` 作异步路径对照。
保持 NV15 的逐帧大小/MD5 必须匹配软件参考，日志不得有 MPP 断言或解码错误，不得挂死，
并保留 EOS/reset/close 时间线及 MPP 会话/设备 FD 证据；继续复测 VP9 与 AV1 8bit。
本机 sanitizer 与模拟 MPP 回归不能代替以上实机验收。

测试输出位于板端 `/mnt/data/haos-validation-evd0i4gh/`，公开样本在其 `public-codecs/`；
初次日志、复测 `retest.log`、`retest.summary.json` 及逐项 FD/库/会话证据均保留。
复验结束无 ffmpeg 或 MPP/RGA 会话，RGA 负载为 0，温度约 49.9°C；复验内核新增日志为 0，
Core/Supervisor 仍健康。媒体复验时唯一 failed unit 是 r2 OTA jq 依赖故障；随后日志复查
另发现控制台 auto-restart（不会列入 `systemctl --failed`），见「控制台与日志复查」。未掩盖或清除。

### 宿主媒体基线（2026-12-08）

实测镜像为运行 `48035410700`，版本 `18.5.dev480354107000001`，overlay 提交
`9b26327369b30d15e84f3cb2b4cfa1bc4269366d`。使用宿主 `/usr/bin/ffmpeg` 8.1.3，
MPP 固定 `9b56348c`、librga API 1.10.6、RGA 驱动 1.3.13；没有借用容器 FFmpeg。

- H.264、HEVC、VP9、AV1 独立硬解：三个分辨率各 180 帧，共 12 项全部通过。
- H.264/HEVC 独立硬编：三个分辨率 CBR 以及 1080p VBR，共 8 项通过并独立复测。
- 四解码 × 两编码 × 三分辨率真正缩放：24 条链路通过，尺寸分别为 1080p→720p、
  2K→1080p、4K→2K；强制 RGA3 core0、RGA3 core1、RGA2 core0 各一项亦通过。
- 采集宿主进程、库、MPP/RGA FD 与会话；核对输出格式、尺寸、30/1 帧率及 180 帧，
  并完整软件解码硬编码输出。软件解码只用于检查输出，不替代被测硬件路径。
- 所有 H.264/HEVC 编码退出均出现 4 条 `mpp_mem_pool_put invalid mem pool ptr`，
  即使退出码为 0 也不能判为健康。MJPEG 640×480 硬编码退出 187、输出 0 帧。
- 强制 RGA2 出现 DMA attachment 映射 EIO，随后 DMA32 CPU staging 成功：
  attempt/success 为 360/360，failure 为 0，结束后 active_count/active_bytes 均为 0。
  缩放仍由 RGA2 硬件完成，但存在 CPU 复制，不能称为全链零拷贝。

以上仅为 8bit NV12 linear、AFBC off、每项 6 秒合成短流，不证明 10bit、AFBC、4K60、
多路并发或长稳。输出缩略图无明显损坏不等于逐像素一致。最高采样温度 60.076°C，
结束后无失败 systemd 服务或残余 MPP/RGA 会话。该基线当时尚需新镜像验收；r2 复验见上文。

### 三个媒体修订（r2 短流已复验，异常路径与长稳仍待验）

- **FFmpeg 编码帧生命周期**：板级补丁分开维护提交帧、独立导入 buffer 和 AVFrame 的
  所有权；正常输出从 packet metadata 收回输入帧，关闭时先结束 MPP，再释放宿主资源，
  不重复释放仍由 MPP 持有的帧。满 async cap 先有限等待排旧包，成功返回前必须提交当前
  输入；put 瞬时拒绝有限重试，LOW_DELAY/排空均不无限阻塞，EOS 只提交一次。
  超时是 fatal 错误，须关闭编码器，不能继续 draining 或伪装干净 EOF。
  H.264/HEVC 的正常排空、提前关闭和失败路径必须在新镜像复测；要求输出帧数完整，
  不再出现 `mpp_mem_pool_put invalid mem pool ptr`，且没有残余会话或资源增长。
- **MJPEG 后端与 HAL**：`rock5b-0003` 从固定官方 BSP 提取 JPEG-only VEPU2 后端，
  仅原位重类型现有 core0，复用主线 MMU，其他核与 NPU 不变；独立映射 cache-clear，
  要求单次完整 184 寄存器 WRITE，按最终格式/stride/旋转验证活跃平面 FD/pin 和完整
  输入/输出 DMA 范围，拒绝未使用 DMA 寄存器及遗漏活跃寄存器的自定义表。
  完整行保守校验可能要求边缘裁剪缓冲保留尾部空间；slice IRQ 不作为整帧完成。
  MPP 板级补丁用真实 bit18/19
  选择既有 JPEG HAL identity18，其初始化选择实际 client19，不伪造 bit18。
  新镜像需先确认真实 client19，再验证 640×480 MJPEG 输出的格式、尺寸、帧数和完整
  软件解码；同时复测 H.264/HEVC 与异常结束清理。编码器列在 FFmpeg 中不等于后端可用。
- **RGA2 前置兼容映射**：`rock5b-0004` 通过合法 IOMMU attachment/map 检查原始 SG
  物理页，确认高地址后直接进入原有 job 共享 DMA32 staging，避免先失败一次的 SWIOTLB
  映射；低地址仍直接 DMA，未知情况保留原路径及精确 EIO fallback。保留别名、预算和
  成功且 quiesced 后回写的门禁，不扩大 CMA/SWIOTLB。新镜像应复测强制 RGA2 真正缩放、
  高低地址输入、别名及局部写入，检查成功/失败与结束后 active counters；高地址仍有
  CPU 复制，不能称为零拷贝，也不能要求所有未知映射的 EIO 一律消失。

这些补丁由既有 `BR2_GLOBAL_PATCH_DIR` 板级目录应用，固定软件版本和 109 个上游补丁
不变。不引入 V4L2 插件或替换主线内核/NPU 驱动；正式 r1 不包含本轮修订。

### 无显示器 ELD 日志限速（r3 实机后新增）

r3 实机在无显示器时仍有两类重复日志：`rock5b-0001` 已限速 ASoC
`snd_soc_dai_prepare()` 的 `-ENODEV`，但 `snd_parse_eld()` 每次探测还会用
`dev_info()` 打印 `HDMI: Unknown ELD version 0`。新增 `rock5b-0005` 只把后者改为
`dev_info_ratelimited()`，保留首次报告和 ratelimit 丢弃计数，不改变 ELD 解析结果或
`-EINVAL` 返回。这里不禁用 HDMI 或 `hdmi_sound`：官方板默认启用显示与 HDMI 音频，
禁用会改变接显示器时的既有功能，不能只靠关闭声卡解决无显示器日志问题。
新镜像应在无显示器、PulseAudio 运行时确认 ELD 提示停止增长，并在接显示器后复验
HDMI 音频仍可用。

### r2 发布前本地验证（历史记录）

2026-12-09 全仓 166 项测试通过，无失败或跳过；其中 FFmpeg 3 项、JPEG 8 项、
RGA CSC/staging 9 项和媒体审计 10 项。三项修复的相关子树在 `git apply` 与
`patch -p1 -F0` 下结果一致，无 fuzz、offset 或 reject；实际函数由宿主 C
ASan/UBSan 测试覆盖。FFmpeg 包含真实 legacy 编码框架及重复释放等负对照，JPEG
覆盖完整寄存器请求、输入/输出 DMA 范围、IRQ/失败路径与固定 HAL 几何/选择，
RGA 覆盖高低地址、共享别名、局部写入和回写门禁。固定 MPP HAL 联测依赖本机缓存，
新 CI 缺少缓存时会跳过该项，不能把本机 166 项覆盖视为 CI 同等覆盖。
这些单线程 mock 不证明真实 DMA/cache、并发和中断恢复；本轮 Python 语法、
文档相对链接与非补丁文件空白检查通过，补丁上下文行保留统一 diff 所需前缀。
109 个上游补丁逐字节未改，固定内核、NPU、FFmpeg、MPP、librga 不变。发行修订号
递增为 r2；镜像工作流更新未来 Release 说明，并补齐最终 rootfs 的 Python、OTA 服务
启用链接与 Supervisor 扩展文件/内容/执行权限门禁，签名流程未改。
发布前 OS/媒体独立复审未发现新的确定 P1/P2；该轮本地验证时 r2 尚未构建。
后续 r2 已刷入实机并完成上述短流检查，r3 已构建装板并完成冷启动复核，r4 尚未构建。
另在已有 Core stable 镜像的只读、禁网临时容器中，将真实 aiohttp 3.14.5 与生产
Unix 服务联测，验证版本/bundle/ready 路径、peer UID/0600、禁用 DNS/TCP/代理、
ready 失败和 socket 丢失拒绝安装及文件清理。服务调用的校验 helper 输出为合成载荷，
Supervisor 平台与 RAUC 仍为替身；不代表正式 Supervisor 容器初始化、HA 界面、
真实签名包安装或开发板验收。

此前签名流程使用临时测试证书和隔离解包的 RAUC `1.15.1` 完成合成载荷
verity 打包、双重验签及两套清单检查；正式 r1 后由 CI 构建发布，见上文。
本轮未接触正式私钥、刷写或执行升级；签名仍仅由 CI 的独立 runner 使用既有 Secret。
此前授权的正式 r2、r3 完整构建已执行，r2 已在实机完成媒体复验，r3 已装板完成冷启动复核；
r4 的提交、推送和构建以实际授权与 CI 结果为准，本轮不执行板端安装或重启。
管理器分支的提交推送与 dev 构建由用户授权，本轮完成后触发 `rock5b-manager-build`，
构建终态与板端验收仍以 CI 和实测为准。

### 尚未在实机上验证

以下各项都**没有在 Rock 5B 实机上测试过**，使用前请自行确认：

- GPU（Panthor）的实际使用。驱动的加载和初始化已在实机上确认（见上文），在板子上用
  GPU 渲染还没有测试。
- Android binder IPC 与 binderfs：仅由 CI 确认编译进了内核，设备节点、binderfs 挂载和
  容器内 Android 的实际使用都没有在实机上验证。
- GPU 从主线 Panthor 改为厂商 Mali Valhall kbase（`/dev/mali0`）：6.12 BSP 源码针对
  6.18.68 的编译（前向移植修补）以 CI 构建为准，模块加载、`/dev/mali0` 与 libmali
  渲染都还没有在实机上验证。
- 从 SD 卡和 NVMe 启动。
- FFmpeg 异常关闭、RGA2 高低地址/别名/局部写入等边界；r2 正常短流已复验，见上文。
- HEVC Main10、高分辨率 10bit、P010、AFBC、4K60、多路并发、长稳及 RGA 逐像素正确性。
  VP9/AV1 10bit 小样本单次解码已通过；AV1 10bit 循环输入已发现断言，未解决。
- 正式（stable）镜像的在线安装。dev 镜像经管理器「URL 安装」和手动 `rauc install` 已在板端多次
  成功，板端能看到 stable 候选版本；stable 镜像本身尚未在板端安装。
- 管理器容器页的加载项列表/受控生命周期/日志、运行中 addon 容器的「进入容器」预选及终端连接；
  目前仅通过隔离 fixture 与本地演示浏览器检查，未在实机 HA/Supervisor 与真实容器上验证。
- 管理器文件页的浏览/编辑/上传/下载与 mkdir/rename/delete；2026-12-26 已在板端验证
  data/overlay 写入、boot vfat 临时文件写入删除、root broker 写权限、乐观并发冲突、
  只读 root 与受保护目录拒绝；尚未在实机确认 overlay 绑定挂载（`/etc/default`、`/etc/dropbear`、
  `/root/.ssh`）的持久写入、boot vfat 的权限/属主细节，以及大文件分块传输的性能与掉电落盘。
- 「刷写」一节中的步骤。

### 在设备上确认各项功能

通过串口登录后执行，连接方法见「连接开发板调试」。状态查询命令为只读；本节还包含
写入 MPP 采样间隔、手动风扇档位、媒体测试输出/日志，以及容器拉取、配置和启动等操作，
**整节并非只读**。执行前核对影响、存储空间与现有负载；不会自动清理已有容器、文件或环境。
媒体命令示例本轮未执行、未实测。每组说明输出能证明什么及其边界。

GPU（当前使用厂商 Valhall kbase，需要包含 `package/mali-valhall` 的镜像；下列实机记录来自
此前使用 Panthor 的镜像，kbase 镜像尚未在板端复核）：

```
lsmod | grep -E "valhall_kbase|panthor"
dmesg | grep -i -E "mali|panthor|valhall"
ls -l /dev/mali0
ls -l /dev/dri
ls -l /dev/dri/by-path
```

- kbase 镜像上 `lsmod` 列出 `valhall_kbase`（不再加载 `panthor`），`dmesg` 有
  `Mali g29p1-11eac0` 与 `mali 00000000.fb000000.gpu: Probed as mali0` 一类记录，
  `/dev/mali0` 存在，说明 GPU 由厂商驱动接管。
- 2026-12-08 在镜像 `18.5.dev478572833020001`（Panthor）上的输出：

  ```
  panthor               143360  0
  drm_gpuvm              36864  1 panthor
  gpu_sched              40960  1 panthor
  drm_exec               12288  2 drm_gpuvm,panthor
  drm_shmem_helper       28672  1 panthor
  ```

- `dmesg` 中有固件的信息（`Firmware git sha`、`CSF FW using interface`）和
  `Initialized panthor 1.5.0 for fb000000.gpu on minor 1`，没有固件加载失败的日志，说明
  GPU 已启动。实测这段日志出现在启动约 4.3 秒时。
- 以上两项只说明驱动加载成功，在板子上用 GPU 渲染还没有测试（Frigate 不使用 GPU，见下文
  「用 Frigate 测试」）。
- 设备节点（2026-12-08 实测）：`ls -l /dev/dri/by-path` 显示 `card1` 和 `renderD128` 属于
  GPU（`platform-fb000000.gpu`），`card0` 是显示控制器。Panthor 既注册 `card*` 节点，也注册
  `renderD*` 节点。NPU 驱动在 Panthor 之后加载（启动约 4.4 秒时），内核日志中的
  `Initialized rknpu 0.9.8 for rknpu on minor 2` 对应的节点是 `card2`。剩下的 `renderD129`
  在 `by-path` 下没有链接，按排除法属于 NPU，这一点还没有直接核对。
- 节点编号取决于各个驱动的加载顺序。GPU 驱动没有加载的镜像上，NPU 的节点是 `card1` 和
  `renderD128`；GPU 驱动加载之后，NPU 的节点变为 `card2` 和 `renderD129`。所以向容器传递  设备时要把整个 `/dev/dri` 一起传递，不要写死节点的编号。

Android binder 与 binderfs（需要包含 binder 配置的镜像，尚未在实机执行）：

```
zgrep -E "^CONFIG_ANDROID_BINDER" /proc/config.gz
ls -l /dev/binder /dev/hwbinder /dev/vndbinder
mkdir -p /tmp/binderfs && mount -t binder binder /tmp/binderfs && ls -l /tmp/binderfs; umount /tmp/binderfs
grep binder /proc/filesystems
```

- `zgrep` 应列出 `CONFIG_ANDROID_BINDER_IPC=y`、`CONFIG_ANDROID_BINDERFS=y` 和
  `CONFIG_ANDROID_BINDER_DEVICES="binder,hwbinder,vndbinder"`。
- 三个 `/dev/*binder*` 节点由内建驱动在启动时创建，属主为 root、权限 0600。
- `mount` 这一条不是只读操作：它挂载一个临时的 binderfs 用于确认，列目录后立即卸载。
  新挂载的 binderfs 只有 `binder-control` 一个节点，具体设备由使用者在自己的 IPC 命名空间里创建。
  执行失败时用 `dmesg | tail` 查看原因。

HDMI 音频日志限速（需要包含提交 `54a9b7c` 的镜像）：

```
dmesg | grep -c "ASoC error"
```

- 统计 ASoC 错误的条数。没接显示器时错误仍会发生，但日志被限制为每分钟最多
  10 条，所以条数应缓慢增长。修复前的镜像每秒增加约一千条。
- 2026-12-08 在镜像 `18.5.dev478572833020001` 上（没接显示器）的输出是 `10`，串口没有被
  刷屏。

NPU：

```
lsmod | grep rknpu
dmesg | grep -i rknpu
ls -l /dev/dri
cat /sys/kernel/debug/rknpu/version
cat /sys/kernel/debug/rknpu/load
```

- `dmesg` 中有 `Initialized rknpu`，`version` 输出 `RKNPU driver: v0.9.8`，说明驱动已
  加载。`load` 显示三个核心各自的占用率，空闲时为 0%。
- 设备节点：驱动创建一个 `card*` 和一个 `renderD*`，编号取决于各个驱动加载的顺序（见
  上文 GPU 一组）。日志末尾 `on minor N` 中的 `N` 就是 `card*` 的编号。2026-12-08 的镜像
  `18.5.dev478572833020001` 上，NPU 的节点是 `card2`（日志为 `on minor 2`）和
  `renderD129`（按排除法，还没有直接核对）。
- 运行模型还需要用户态运行库 `librknnrt.so`，它不在镜像里，由应用容器自带。
- 2026-12-08 在容器里用 Frigate 0.18.4（`rknn` 检测器，模型 `frigate-fp16-yolov9-t`）实测：
  视频画面中有目标时，`load` 读到的 Core0 占用率在 25% 到 59% 之间，另外两个核心为 0%
  （Frigate 默认只用一个核心）。检测进程打开的节点是 `/dev/dri/card2`，没有打开
  `renderD129`。查看是哪个进程打开了节点的命令是
  `ls -l /proc/*/fd 2>/dev/null | grep /dev/dri`。详细结果见下文「用 Frigate 测试」。
- `card*` 节点只允许 `root` 用户和 `video` 组读写，`renderD*` 节点所有用户都可以读写。
  应用需要在自己的容器里使用 NPU 时，把整个 `/dev/dri` 传递给容器。

视频编解码与 2D 加速：

```
ls -l /dev/mpp_service /dev/rga /dev/dma_heap
cat /proc/mpp_service/version
cat /sys/kernel/debug/rkrga/driver_version
```

- 较早镜像输出 `6.18-rkvenc-fwport` 和 RGA `v1.3.11`；运行 `48035410700` 的宿主
  基线已报告 RGA `v1.3.13`，包含 `rock5b-0002`。新增 `0004` 不改变驱动版本，版本字符串
  不能证明该修复已应用。设备节点或 codec 列表不能代替硬件测试。Frigate 自带 FFmpeg
  只验证 H.264 解码及同尺寸 RGA filter/session；宿主四解码、两编码、1080p/2K/4K
  真正缩放的独立短流结果见「宿主媒体基线」，本轮修复后的结果仍待新镜像验收。

用 Frigate 测试（2026-12-08 实测）：

- 官方镜像固定为
  `ghcr.io/blakeblackshear/frigate@sha256:e2c3194850cf33a2fa90483ab952f14faf90fab72fb90e2be3288de8b6325a4a`
  （当时 `stable-rk`，Frigate `0.18.4-e078001`），使用**容器自带 FFmpeg 6.0**，不是宿主 FFmpeg。
  检测器 `type: rknn`，模型 `frigate-fp16-yolov9-t`（320×320），`ffmpeg.hwaccel_args` 为
  `preset-rkmpp`；循环输入 H.264 768×432@12fps，检测 5fps。没有修改 Frigate 的代码，
  不假定读者已拥有这份样本。
- 当时测试容器使用 `shm_size: 512m`、放宽的 security 设置，并在 LAN 开放**未认证的 5000
  端口**；这些仅为当时测试条件，**不是生产部署模板**。重现前自行评估设备权限、安全限制和
  网络隔离，不照搬为日常服务，也不会自动停止/删除已有容器或清理测试环境。
- NPU：模型加载成功，单次推理约 33 毫秒。检测运行时 `/sys/kernel/debug/rknpu/load` 中
  Core0 的占用率为 25% 到 59%。
- 视频解码：Frigate 启动的 `ffmpeg` 带有 `-hwaccel rkmpp -hwaccel_output_format drm_prime`，
  使用 `scale_rkrga`，但输入/输出均为 768×432，**仅验证 filter/session，非真正缩放**。
  `/proc/mpp_service/sessions-summary` 列出该进程在 `fdc38100.video-codec` 上的会话，
  `/sys/kernel/debug/rkrga/load` 列出它的两个 RGA 会话；检测进程实际打开 `/dev/dri/card2`，
  无 `/dev/rknpu`。这些证据仅对应这次容器负载，不覆盖宿主新媒体包。
- 解码器的占用率需要先设定采样间隔才会显示：`echo 1000 > /proc/mpp_service/load_interval`，
  然后 `cat /proc/mpp_service/load`。样例视频的分辨率和码率都很小，两台解码设备的读数只有
  0.23% 到 0.28%。这个设定重启后失效。
- CPU 占用：硬件解码时 `ffmpeg` 进程约占单核的 4%。同一段视频用软件解码也是约 4%，在这个
  测试条件下看不出差别，分辨率或路数增加后是否有差别还没有测试。
- Frigate 不使用 GPU，它的 Rockchip 加速只用到 NPU、视频编解码器和 RGA，所以 GPU 的实际
  使用仍未验证。
- 容器需要传递 `/dev/dri`、`/dev/dma_heap`、`/dev/rga`、`/dev/mpp_service`，并把宿主机的
  `/sys` 以只读方式挂载进来。传递 `/dev/dri` 时要传整个目录，不要只传 `renderD*` 节点。

#### 宿主媒体验收（8bit 短流基线已测，本轮修复与扩展待复验）

先验证**独立解码、独立编码**，再加入 RGA，避免把 RGA 失败误判为解码失败。
基础表面为 **8bit NV12 linear**（DRM PRIME 承载；`-afbc off`）；不默认 AFBC 或 10bit 可用。

| 级别 | 分辨率/帧率 | 必验内容 |
|------|-------------|----------|
| 基础必验 | 1920×1080@30fps | H.264/HEVC/VP9/AV1 四解码；H.264/HEVC 两编码（Main 8bit）；下列八条链路 |
| 高分辨率必验 | 2K 2560×1440@30fps、4K 3840×2160@30fps | 同上，独立编解码与八条链路逐档验证，不能仅测 1080p |
| 扩展 | 4K60 解码、10bit 解码/RGA、并发多路 | 在基础通过后分别测量，不宣称支持 10bit 编码或 4K60 编码 |

解码样本覆盖 H.264 Baseline/Main/High、HEVC Main 8bit、VP9 Profile 0 长流及 AV1 Main
（含 film grain 样本）。编码分别验证 CBR/VBR，示例可用 `-rc_mode CBR` 或 `-rc_mode VBR`；
确认日志的实际模式及码率变化。HEVC Main10、VP9 Profile 2、AV1 10bit 解码单独作为扩展。

八条链路均为「硬解 → RGA → Main 8bit 硬编」，每个必验分辨率都要覆盖：

| 输入硬解 | RGA | 输出硬编 |
|----------|-----|----------|
| H.264 | NV12 linear | H.264 |
| H.264 | NV12 linear | HEVC |
| HEVC | NV12 linear | H.264 |
| HEVC | NV12 linear | HEVC |
| VP9 | NV12 linear | H.264 |
| VP9 | NV12 linear | HEVC |
| AV1 | NV12 linear | H.264 |
| AV1 | NV12 linear | HEVC |

同尺寸处理和**真正缩放**分开记录：除逐档同尺寸输出外，1080p→720p、2K→1080p、4K→2K
验证 RGA 尺寸变化，不能以同尺寸 session 代替缩放。每项保留输入/输出 ffprobe、实际帧数/
吞吐（目标至少 30fps）、丢帧、错误日志及画面正确性；并发另记路数、温度和每路 fps。
**NV15 ≠ P010**：前者是紧凑 10bit 布局，后者是 16bit 容器。10bit 硬解成功与 RGA 处理/
格式转换分开验收，核对实际 DRM fourcc、modifier、stride 和输出位深，不将 NV15 重命名为
P010，也不把降为 NV12 的结果算作保持 10bit；某格式失败单独记录，不覆盖 8bit 基线。

以下仅是可粘贴的**宿主**示例，不是已通过的测试。先刷入含本轮版本的镜像，准备有来源、
时长足够的四种 8bit 样本（分别覆盖三个必验分辨率/30fps）；不提供或假定样本已存在。
先检查宿主二进制及组件，缺项就停止，不切换到容器 FFmpeg 或软件编码器：

```bash
/usr/bin/ffmpeg -version
/usr/bin/ffprobe -version
/usr/bin/ffmpeg -hide_banner -buildconf
/usr/bin/ffmpeg -hide_banner -hwaccels
/usr/bin/ffmpeg -hide_banner -decoders
/usr/bin/ffmpeg -hide_banner -encoders
/usr/bin/ffmpeg -hide_banner -filters
for c in h264 hevc vp9 av1; do /usr/bin/ffmpeg -hide_banner -h decoder=${c}_rkmpp; done
for c in h264 hevc; do /usr/bin/ffmpeg -hide_banner -h encoder=${c}_rkmpp; done
/usr/bin/ffmpeg -hide_banner -h filter=scale_rkrga
```

列表应有四个 `*_rkmpp` 解码器、两个编码器、`rkmpp` 硬件上下文和 `scale_rkrga`；
**这些只证明组件存在，不证明硬件工作**。选定一份实际样本及匹配的解码器：

```bash
IN='/mnt/data/替换为实际8bit样本.mp4'
DEC=h264_rkmpp  # HEVC/VP9/AV1 样本分别用 hevc_rkmpp/vp9_rkmpp/av1_rkmpp
if test -r "$IN"; then
    /usr/bin/ffprobe -v error -select_streams v:0 \
      -show_entries stream=codec_name,profile,width,height,pix_fmt,r_frame_rate,avg_frame_rate,bits_per_raw_sample \
      -of default=noprint_wrappers=1 "$IN"
else
    printf '请先提供实际样本并修改 IN\n' >&2
fi
# 独立硬解：无 RGA、无压缩编码；下载 NV12 仅用于检查帧输出
test -r "$IN" && /usr/bin/ffmpeg -hide_banner -loglevel verbose -xerror \
  -hwaccel rkmpp -hwaccel_output_format drm_prime -c:v "$DEC" -afbc off \
  -i "$IN" -map 0:v:0 -an -t 60 \
  -vf 'hwdownload,format=nv12' -c:v rawvideo -fps_mode passthrough -f null -
```

独立硬编无需预存视频，用生成的 NV12 帧隔离解码/RGA。以下六个案例（两编码×三分辨率）
会在 `/mnt/data` 写文件；`-n` 拒绝覆盖，失败即停止，不使用 `libx265` 等软件压缩编码：

```bash
for SIZE in 1920x1080 2560x1440 3840x2160; do
    for ENC in h264_rkmpp hevc_rkmpp; do
        OUT="/mnt/data/encode-${ENC}-${SIZE}-30.mp4"
        /usr/bin/ffmpeg -n -hide_banner -loglevel verbose -xerror \
          -f lavfi -i "testsrc2=size=${SIZE}:rate=30" -t 60 -an \
          -vf format=nv12 -c:v "$ENC" -profile:v main -rc_mode CBR -b:v 20M "$OUT" || break 2
        /usr/bin/ffprobe -v error -count_frames -select_streams v:0 \
          -show_entries stream=codec_name,profile,width,height,pix_fmt,avg_frame_rate,nb_read_frames \
          -of default=noprint_wrappers=1 "$OUT" || break 2
    done
done
```

转码示例：沿用已核对的 `IN`/`DEC`；依次替换为表中的四输入和两输出，共八条，三个分辨率
均要复测。先设 `W/H` 为输入尺寸验同尺寸，再改为上述缩放目标；不要只改输出尺寸冒充 2K/4K
输入。`scale_rkrga` 需要 DRM PRIME 帧，普通软件帧不能直接送入此 filter。

```bash
ENC=hevc_rkmpp  # 另一输出用 h264_rkmpp
W=1280; H=720  # 1080p→720p 示例；同尺寸或其他档位需按上表修改
OUT="/mnt/data/transcode-${DEC}-${ENC}-${W}x${H}.mp4"
test -r "$IN" && /usr/bin/ffmpeg -n -hide_banner -loglevel verbose -xerror \
  -hwaccel rkmpp -hwaccel_output_format drm_prime -c:v "$DEC" -afbc off \
  -i "$IN" -map 0:v:0 -an -t 60 \
  -vf "scale_rkrga=w=${W}:h=${H}:format=nv12:force_original_aspect_ratio=disable" \
  -c:v "$ENC" -profile:v main -rc_mode CBR -b:v 20M -fps_mode passthrough "$OUT" && \
/usr/bin/ffprobe -v error -count_frames -select_streams v:0 \
  -show_entries stream=codec_name,profile,width,height,pix_fmt,avg_frame_rate,nb_read_frames \
  -of default=noprint_wrappers=1 "$OUT"
```

**硬件证据**：在测试仍运行时，从另一控制台取实际宿主 FFmpeg PID（可先用 `pidof ffmpeg`，
再核对可执行文件，排除 Frigate 的进程）；记录加载的宿主库、实际 FD 和与该 PID 对应的
MPP 解码/编码 session，含 RGA 的链路还须有 RGA session/任务证据。驱动节点、codec 列表、
CPU 低占用或命令退出码都不能单独算硬件通过，输出还要独立检查画面和 Main 8bit 码流。

```bash
PID=1234  # 替换为仍在运行的宿主测试 PID，勿直接沿用这个示例值
if test -d "/proc/$PID"; then
    readlink "/proc/$PID/exe"
    grep -E 'lib(avcodec|avfilter|rockchip_mpp|rga)' "/proc/$PID/maps"
    ls -l "/proc/$PID/fd"
    cat /proc/mpp_service/sessions-summary
    cat /sys/kernel/debug/rkrga/load
fi
```

逐项把证据与输入、命令、PID 对齐；若任务太短抓不到，使用更长的实际样本重新采集，
不能以没有 session 的结果宣布成功。测试后的文件、容器和采样设置由操作者核对处理，
本文不自动清理，也不自动改变现有负载。

风扇与温控：

```
for c in /sys/class/thermal/cooling_device*; do echo "$(cat $c/type) $(cat $c/cur_state)/$(cat $c/max_state)"; done
cat /sys/class/hwmon/hwmon*/pwm1
cat /sys/kernel/debug/pwm
cat /sys/class/thermal/thermal_zone0/temp
```

- 第一条列出所有散热设备。类型为 `pwm-fan` 的那一行，两个数字分别是当前档位和最高档位
  （最高为 6）。
- `pwm1` 是写入风扇的 PWM 值，范围 0 到 255。待机温度低于 55 °C 时档位为 0、值为 0，
  **此时风扇不转是正常的**；温度超过 55 °C 进入第 1 档（120），超过 65 °C 后逐级升到
  最高档（255）。
- `/sys/kernel/debug/pwm` 显示 PWM 控制器的状态，`enabled` 表示正在输出，
  `actual configuration` 一行的两个数字分别是高电平时间和周期，单位为纳秒。
- 最后一条是 SoC 温度，单位为 0.001 °C。
- 风扇是两线风扇，接在主板的 2 针风扇接口上，没有转速信号。要确认风扇能转动，可以手动
  设定档位再观察：

  ```
  echo 6 > /sys/class/thermal/cooling_device0/cur_state   # 最高档，PWM 255
  echo 1 > /sys/class/thermal/cooling_device0/cur_state   # 最低档，PWM 120
  echo 0 > /sys/class/thermal/cooling_device0/cur_state   # 关闭
  ```

  温度低于 55 °C 时，温控不会改写手动设定的档位，风扇会一直保持到再次设定为止，所以
  观察之后要写回 `0`。

有线网络：

```
dmesg | grep -i r8169
ip -br link
```

- 状态为 `UP`，且 `dmesg` 中有 `Link is Up - 2.5Gbps/Full`，说明网卡工作正常。
- 包含网卡固件的镜像不应再出现 `Unable to load firmware rtl_nic/rtl8125b-2.fw`。
  2026-12-08 在镜像 `18.5.dev478572833020001` 上确认不再出现这一行。
  出现这一行时网卡仍然可用。

### 已知限制

- 在提交 `389f92a` 之前构建的镜像不能启动，包括 `rock5b-dev` 上的
  `haos_rock5b-18.5.dev476273582910001`。原因是内核配置缺少电源管理芯片 RK806 的 SPI 接口
  驱动，eMMC 和 SD 卡控制器拿不到供电控制，内核启动后停在 `Waiting for root device`。
  实机串口日志已确认 DDR 初始化、SPL、U-Boot 和内核启动本身都正常。`389f92a` 加入的修复
  已在实机上确认有效。
- 在 GPU 改为模块（`CONFIG_DRM_PANTHOR=m`）之前构建的镜像可以启动，但 GPU 没有初始化，
  包括 `rock5b-dev` 上由运行 `47650467426` 构建的镜像。同时，这些镜像在没接显示器时
  串口会被 HDMI 音频的错误日志持续刷屏。
- 在提交 `c8db685`（2026-12-06）之前构建的镜像都开启了 EROFS 去重，包括 `rock5b-dev` 上
  早于 `haos_rock5b-18.5.dev476273582910001` 的镜像，以及 `rock5b-stable` 和
  `rock5b-18.5` 中的现有镜像。按上面的原因，这些镜像可能有个别文件无法读取，这一点没有
  在旧镜像上确认过，不建议再使用。从 `haos_rock5b-18.5.dev476273582910001` 起已关闭去重。
- 内核补丁系列面向 Linux 6.18.x；官方升级到其他内核大版本后需要重新移植。
- 启动日志中的 `rkvdec2_init: No niu aclk reset resource define` 和
  `shared_niu_a is not found` 不是故障。解码器驱动会额外查找两个可选的复位信号，
  RK3588 的设备树没有提供它们，驱动跳过这两步复位后继续初始化。上游 ysp 的文档
  （`docs/gotchas.md`）把它列为无害的启动信息。H.264 硬解已有上述 Frigate 容器证据，
  宿主四种硬解的 8bit 短流结果另见「宿主媒体基线」；不能凭该启动日志判定解码是否可用。
- 实时时钟芯片（hym8563）在通电时没有有效时间，启动日志中出现
  `rtc-hym8563 6-0051: no valid clock/calendar values available`，并且
  `systemd-time-wait-sync.service` 在等待对时超时后启动失败。联网对时之后系统时间正常，
  实时时钟也被写入了有效时间。
- 启动日志中有 `GPT:Alternate GPT header not at the end of the disk`。用 `sgdisk -v`
  检查磁盘时没有报告问题，系统可以正常启动和读取分区表。
- 在加入 `BR2_PACKAGE_LINUX_FIRMWARE_RTL_8169` 之前构建的镜像不包含网卡固件
  `rtl_nic/rtl8125b-2.fw`，包括 `18.5.dev476504674260001`。驱动在启动约 35 秒时报告
  `Unable to load firmware rtl_nic/rtl8125b-2.fw (-2)`，之后网卡照常工作。
  固件缺失是否影响网卡的其他功能没有测试。
- 原始 forward-port 编解码后端在 `MPP_CMD_SET_REG_ADDR_OFFSET` 请求被拒绝时不向上
  返回错误，而是记录日志后继续执行，此时任务不含被拒绝的寄存器偏移。本轮新增的
  VEPU2 JPEG 后端不沿用该行为：无效偏移请求会使任务提交失败。
- `rock5b-dev` 中 2026-11-14 和 2026-11-15 的 dev 镜像由临时密钥签名，与当前
  证书不兼容，不要再使用，也不要基于它们做在线升级。
- `rock5b-stable` 和 `rock5b-18.5` 中的旧镜像保留不动。当前 stable 按官方基线和
  `ROCK5B_REVISION` 去重，同一官方 18.5 源码递增为 `rock5b-18.5-r3`，对应 `18.5.0.3`。
  不受旧标签阻止或覆盖旧资产；r2 实机短流已验，r3 已构建发布并装板完成冷启动复核，
  r4 发行终态以 CI 和五项资产核验为准，不以推送代替发布；管理器分支 dev 构建不占修订号。

### 19.0 dev 三通道回归与差异（2026-12-28）

上游基线为 `home-assistant/operating-system` 提交 `4dff12b5`、Buildroot `c3ac9875`、
内核 `6.18.68-haos`；109 个 `rk3588-fwport-0001..0109` 与本分支 5 个 `rock5b-0001..0005`
补丁与 ysp `origin/main` 的 `forward-port-rk3588` 逐字节一致。
板端当前镜像为 `19.0.dev522493252700001`（B 槽，`BOOT_ORDER=B A`，A/B left 3/3）；
上一轮镜像为 `19.0.dev522332376860001`（A 槽）。
宿主 Python 为 3.12.16，Core/Supervisor 容器为 3.14.10。

与 18.5 的三个差异及对应修订：

- 19.0 dev 把 `/usr/bin/ha` 从 rootfs-overlay 移到 `BR2_PACKAGE_HA_CLI`（经
  `/run/supervisor/supervisor/host/supervisor.sock` 直连 Supervisor）。`rock5b_defconfig`
  原先未启用，且本仓 `configs/../Config.in` 基于 18.5、缺少上游 19.0 dev 新增的
  `package/ha-cli/Config.in` 注册行，导致启用项会被 `make rock5b_defconfig` 静默丢弃；
  两处一并补齐，并在 CI 的已解析配置审计中加入 `BR2_PACKAGE_HA_CLI=y` 门禁。
  缺少 `ha` 时 6 项依赖它的管理接口返回 `host command unavailable`，且自动备份列表
  不可读会拦下 OTA（需显式 `skip_backup`）。
- systemd 256 的 `getty-generator` 不把 `console=` 的波特率传给 `agetty`，上游默认
  `--keep-baud 115200,57600,38400,9600` 在 SIPEED UARTx4 HS 上落到 57600 7N1，与
  `cmdline.txt` 的 `console=ttyS2,1500000n8` 不一致。新增
  `serial-getty@.service.d/1500000n8.conf` 固定 `-8 1500000`；旧镜像登录串口时仍需
  先试 57600 7N1 再试 1500000 8N1，且串口必须串行使用（`flock` + `TIOCEXCL`、
  逐字符输入）。
- Python 3.12 的 `StreamWriter.wait_closed()` 在客户端异常断开时可能挂起，使 broker
  `handle()` 无法递减客户端计数，12 个孤儿连接即耗尽上限并让管理界面全部返回 403。
  私有协议统一改用带超时的 `close_writer()`，超时后调用 `transport.abort()`； broker
  读帧显式限定 10 秒。

三通道回归清单（最终镜像 `19.0.dev522493252700001`）：

| 通道 | 入口 | 回归范围 |
|------|------|----------|
| SSH | `ssh -i ~/.ssh/id_ed25519 -p 22222 root@192.168.199.229` | 登录、`ha supervisor info`、`rauc status`、Python 与媒体栈只读检查、管理接口密码 scrypt 校验 |
| 串口 | `/dev/ttyACM1` → `/dev/ttyS2`（1500000 8N1） | 1500000n8 开机阶段内核日志、自动 root 登录、`stty speed` 1500000、`/proc/cmdline`、`ROOT LOGIN ON ttyS2`、MPP/RGA/DRM 设备节点 |
| Web | `http://192.168.199.229:58765` | 46 项 API（42 项成功，4 项既有预览限制）、11 页桌面与 390/320 移动端回归、同源 `Origin` + 会话 cookie/`X-CSRF-Token`、限流与 broker 上限边界 |

本地离线单测 `python3 -m unittest discover -s .github/tests`（575 项，3 跳过）与
`buildroot-external/package/haos-manager-deps/verify-lock.py` 通过。
`8d2f0df` 由 CI `52233237686`（内核校验 `52233237719`）构建为
`19.0.dev522332376860001` 并 URL OTA 装板 A 槽；该镜像确认 1500000n8 生效，但
`ha` CLI 因上述 `Config.in` 缺失未进镜像。`5a54537` 补齐注册与 CI 门禁后由 CI
`52249325270`（内核校验 `52249325286`）构建为 `19.0.dev522493252700001` 并 URL OTA
装板 B 槽，确认 `/usr/bin/ha` 与 6 项依赖接口恢复；新槽位首次软重启需重试约 3 次
才稳定启动（与既有 Rock 5B 引导区更新后重启问题一致）。
GPU 渲染、风扇手动档位、NPU 推理、Frigate、1080p/2K/4K 三分辨率与回滚亦未在本轮实机覆盖。

### 19.0 dev 管理器界面与文档修订（2026-12-28）

提交 `73acf1a`（`rock5b: clarify manager web UI wording and rewrite user guide`）由 CI
`52302656486` 构建为 `19.0.dev523026564860001`（bundle SHA256
`c8a20b0f2c95d01275b22c9ba56177e2ff06a79b11eb63b3d399a1052331ae01`，`.img.xz` SHA256
`6e209cc91298a4af221f1b9bd10835b63480b2d0539108eaff8913aad054e8b5`），经管理器
URL OTA 安装到 A 槽并显式重启；重启后 `BOOT_ORDER=A B`、`BOOT_A_LEFT=3`、`BOOT_B_LEFT=3`、
A/B 均 good，B 槽保留 `19.0.dev522493252700001`。板端验证：46 项 API（42 项成功，4 项既有
预览限制）、11 页桌面 1440×800 与 390/320 移动端浏览器回归无横向溢出、无 JS/console 错误、
无 HTTP ≥400；TTY 只读发现、只读文件下载、任务抽屉操作中文名、设置页生产模式（无演示场景
控件、凭据/端口表单禁用）核对通过。本地 `python3 -m pytest .github/tests -q` 572 项通过、
3 项跳过（1197 subtests），`python3 -m unittest discover -s .github/tests` 575 项（3 跳过）。

### 19.1 dev 管理器交互与文档修订（2026-12-28）

提交 `4f48369`（`rock5b: align manager interactions, demo scenarios and docs`）由 CI
`52329615861` 构建为 `19.1.dev523296158610001`（bundle SHA256
`8789a5bd34d20e6a7e1abbc69c94f961d25e784de4652b5ab069b9888fc7da95`，`.img.xz` SHA256
`2779aff6299e1f783a1c5b944ce0963f09d059619316abd2cb4f447ae3b8b12d`；构建基线为上游
`d62fce624693fff7491793fc0d2f3a32395174bf`、Buildroot
`c3ac9875ad93f900966d2fcba705665be6fe77c7`，内核 `6.18.68-haos`），经管理器 URL OTA
安装到 B 槽并显式重启；重启后 `BOOT_ORDER=B A`、`BOOT_A_LEFT=3`、`BOOT_B_LEFT=3`、
A/B 均 good，A 槽保留 `19.0.dev523026564860001` 可回滚。本提交修正：`demo.sshproof`
中文操作名、OTA 示例版本、只读文件编辑区禁用写入并提供下载、演示设置页 11 个场景（补
“指标采集恢复”）、`log_sources` 8 项名称与前端/手册对齐、终端新建会话（管理器弹窗与
独立 `/terminal` 页原生确认）在请求授权前确认且取消不创建/不卡死，以及清理文档默认密码
明文与过期陈述。板端验证：`ha` CLI、串口 1500000n8、Supervisor/Core/Docker/SSH/NTP 服务
正常；46 项 API（42 项成功，4 项既有预览限制）、8 个日志来源、8 个 TTY（`ttyS2` 当前
控制台）、SSH 22222 与 50 条审计正常；`app.js`/`terminal-client.js`/`keygen.js`/
`terminal.js` SHA256 与仓库一致；终端持久会话、容器终端、断线重连、多窗口、独立页与
移动端浏览器全流程通过（含首次新建确认弹窗取消与勾选确认）；11 页桌面 1440×800 与
390/320 移动端回归无横向溢出、无 JS/console 错误、无 HTTP ≥400；只读文件编辑区
`textarea.readOnly` 生效、保存禁用并提供下载；TTY 面板 8 行正常。本地
`python3 -m pytest .github/tests -q` 572 项通过、3 项跳过（1197 subtests），
`python3 -m unittest discover -s .github/tests` 575 项（3 跳过）。

### 6.18.71 内核升级与 OTA 验证（2027-01-01）

提交 `7857389`（`rock5b: upgrade kernel to ysp 6.18.71 forward-port series`）将内核从
6.18.68 升级到 ysp forward-port 6.18.71 系列：109 个 `rk3588-fwport-*` 替换为 ysp
`b1cc90bb`（series tip `267beb21927c`）从 `v6.18.71..rk3588-video-6.18` 导出的版本，
6 个 `rock5b-*` 本地补丁目标文件在 6.18.68/6.18.71 间未变，官方全局补丁 + 109 个
ysp 补丁 + 6 个本地补丁在 Linux 6.18.71 源码上经 `git apply` 与 `patch -p1 -F0`
零 fuzz/offset 应用通过。本地 `pytest` 578 项通过、3 项跳过，`unittest` 581 项通过、
3 项跳过，`verify-lock.py` PASS。CI 内核校验 `53046099959` 成功，镜像构建
`53046100122` 成功。

镜像 `19.1.dev530461001220001`（`overlay_commit=7857389`，上游 dev `22fca76e`、
Buildroot `c3ac9875`、Python 3.12.16；bundle SHA256
`e4d4cef52aded33ceae19ddaf81aed5a1d6d97b47a6a6d0a95051756767a69bc`，`.img.xz` SHA256
`55a0767c1e69681875810ef3b2af285b79bc3c243545d0da33065927327a0d81`）经管理器
`ota.url_install` 安装到 A 槽并显式重启，重启后执行 `rauc status mark-good booted`；
`BOOT_ORDER=A B`、`BOOT_A_LEFT=3`、`BOOT_B_LEFT=3`，A 槽 booted/good，B 槽保留
`19.1.dev530226738210001` 可回滚，`update_available: false`。

板端复核结果：

- 内核 `6.18.71-haos`（构建时间 `2027-01-01 01:10 UTC`），`ha os info` 报告 A 槽
  `19.1.dev530461001220001`，Supervisor 与 Core 均为 `2026.12.4` 且 healthy，管理器
  HTTP 200，`/usr/bin/ha` 存在；dmesg 无 SError/panic/Oops。
- `/dev/mali0`、`/dev/mpp_service`、`/dev/rga`、`/dev/dma_heap/system-uncached`、
  binder 均存在，`valhall_kbase` 与 `rknpu` 模块已加载。
- go2rtc 1.11.0-rockchip.1：`/api/ffmpeg/hardware` 探测 `h264_rkmpp`、`h265_rkmpp`、
  `mjpeg_rkmpp` 全部 OK；Frigate 0.18.4-rk.10 容器 healthy，`/dev/dri/renderD129`
  别名创建成功，RKNN 模型 `deci-fp16-yolonas_s-rk3588-v2.3.2-2.rknn` 加载成功。
- Redroid 1.0.11（`boot: manual`，重启后经 `ha addons start` 手动启动）：ADB 5555 可连，
  `sys.boot_completed=1`、Android 17、`pid_max=65535`、`system_server` 单进程，
  SurfaceFlinger `Vulkan device initialized: 1` 且 GPU 为 `Mali-G610`，日志中
  DMA-BUF heap 报错为 0。
- ASoC/ELD 限速：连续 20 秒采样 `dmesg | grep -c` 均为 `ASoC error 10 -> 10`、
  `HDMI: Unknown ELD version 10 -> 10`。

本轮未重跑 46 项管理器 API、11 页浏览器回归、长时媒体压力与 AV1/高分辨率媒体边界；
这些仍以前述 `19.1.dev523296158610001` / r2 的既往验证记录为准。

### 19.0 dev 全量 CI 与板端回归（2027-01-02）

提交 `4348a3f`、`e808cbe`、`9acfd66` 完成刷新防跳动、SSH 一键删除确认、终端 5 会话、
加载项「进入容器」直达会话、只读 metrics 令牌与 `/terminal` 内嵌；首次 CI
`53302529951` 因两项终端测试写死 2 会话上限失败，`9acfd66` 改为测试内临时调整上限后，
CI `53303617202`（prepare、`Rock 5B dev 19.0 (full)`、sign-and-publish）全绿，发布
`v2027.01.02-rock5b.53303617202.1` 与 `19.0.dev533036172020001`（overlay `9acfd66`、
上游 `05a7eff`、内核 `6.18.71-haos`、U-Boot `2026.04`；bundle SHA256
`999f06ab77f7100b482f9d8a3c753686d1bac620ee9c5dde9d9c2bd6a68923dc`）。

经 `/mnt/data/haos-ota-stage` 暂存并核对 SHA256 后，RAUC 安装该 bundle 到 B 槽并显式重启；
`rauc status` 显示 B 槽 booted/good、A/B left 3/3，A 槽保留 `19.1.dev530461001220001`。
板端回归：`ha info`、`ha supervisor info`、Docker、Kernel 无 SError/panic；管理器登录、
CSP（`/` 为 `frame-ancestors 'none'`，`/terminal` 为 `'self' http: https:`）、
`/api/state`、`/api/metrics`、26 项只读 API（24 项通过，2 项因故意传入无效参数失败）、
`metrics.token` 轮换/校验/撤销与 `/api/public/metrics` 有效/无效令牌、终端目标与会话；
`app.js`、`terminal-client.js`、`keygen.js`、`terminal.js` 的 SHA256 与 `9acfd66` 一致；
无头 Chrome 11 页在 1440×800、390×844、320×700 无横向溢出、无 console/HTTP ≥400 错误，
独立 `/terminal` 加载 xterm 正常。

本轮发现并修复：`terminal-client.js` 上限文案仍写「最多 2 个」，以及 `webapi.py`
`TERMINAL_SOCKET_LIMIT=4` 小于 `TerminalManager.MAX_SESSIONS=5`，使第 5 个并发终端
WebSocket 连接在握手阶段即被拒绝。现改为 `TERMINAL_SOCKET_LIMIT = TerminalManager.MAX_SESSIONS`
并在 `test_socket_capacity_is_reserved_before_handshake_await` 中断言两者不倒挂；
连同文案修正已纳入 19.0 正式版 r1 镜像并完成板端实测，见下节。

### 19.0 正式版 r1 构建与板端验收（2027-01-02）

提交 `0a1819b` 以 `[release:stable]` 推送，激活正式通道全量构建：CI
`53324634363`（prepare、`Rock 5B stable 19.0 (full)`、`sign-and-publish`）
与内核校验 `53324634345` 全部成功。发布版本 `rock5b-19.0-r1` / `19.0.0.1`
（`overlay_commit=0a1819bfbecec0941b1cad264b674c21c2748fc7`，上游 `19.0`
`05a7eff`，内核 `6.18.71-haos`，U-Boot `2026.04`，Buildroot `c3ac9875`）；
bundle `haos_rock5b-19.0.0.1.raucb` SHA256
`7e46dbcb57d613bd5fdd4a36f7272a109b78deec9d49242fd665bc117241cc9b`，
与 `SHA256SUMS.rock5b` 一致，签名由 `HAOS-CN Rock 5B RAUC Signer` 验签通过。

板端经 `/mnt/data/haos-ota-stage` 暂存 bundle，RAUC 安装到 A 槽并显式重启，
随后 `rauc status mark-good booted`：`BOOT_ORDER=A B`、A/B left 3/3 均 good，
B 槽保留 `19.0.dev533036172020001` 可回滚。板端回归结果：

- `ha os info`：`version: 19.0.0.1`、`version_latest: 19.0.0.1`、
  `update_available: false`；Supervisor/Core 与各系统容器 running；
  `dmesg` 无 SError/panic。
- 管理器：登录、CSP（`/` 为 `frame-ancestors 'none'`，`/terminal` 为
  `'self' http: https:`）、`/api/state`、`/api/metrics`（292 条指标）、
  26 项只读 API（24 项通过，2 项因故意传入无效参数失败）、`metrics.token`
  轮换/校验/撤销与 `/api/public/metrics` 有效/无效令牌、终端目标与会话、
  `app.js`/`terminal-client.js`/`keygen.js`/`terminal.js` SHA256 与 `0a1819b` 一致。
- 终端功能：5 个并发 WebSocket/PTY 会话全部建立，第 6 个在授权阶段被拒并返回
  「终端会话数量已达上限（最多 5 个）」；关闭后名额释放；加载项「进入容器」点击后
  在浏览器登录身份下创建并接入对应 Frigate 容器终端会话。
- 浏览器无头 Chrome：11 页在 1440×800、390×844、320×700 无横向溢出、
  无 console/HTTP ≥400 错误，独立 `/terminal` 加载 xterm 正常。
- 硬件：`/dev/mali0`、`/dev/mpp_service`、`/dev/rga`、
  `/dev/dma_heap/system-uncached` 存在，`valhall_kbase` 与 `rknpu` 已加载；
  go2rtc `h264_rkmpp`、`h265_rkmpp`、`mjpeg_rkmpp` 探测均为 OK。
