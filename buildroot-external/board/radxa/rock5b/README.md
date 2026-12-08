# Radxa Rock 5B (RK3588) 移植说明

本文件是 Rock 5B 移植的总入口。代码位于分支 `rock5b-port`：在官方
[home-assistant/operating-system](https://github.com/home-assistant/operating-system)
之上叠加 `buildroot-external/`。其余文件（`scripts/`、`ota/`、`meta`、
Buildroot 子模块、上游软件包）全部来自官方仓库，不在这里维护。

> **验证状态**：镜像已在实机上启动，有线网络和 Home Assistant Core 可用；启动、
> 网卡等驱动在内核日志中完成初始化；NPU 驱动能加载并注册设备，风扇会随温度调速，
> 也会随手动设定的档位转动。GPU 驱动能加载并完成初始化，没接显示器时串口不再被错误
> 日志刷屏，网卡驱动能加载固件。GPU 的实际使用、硬件编解码、NPU 运行模型和在线升级，
> 还没有在实机上确认，详见文末「验证状态与已知限制」。

## 板级目录文件说明

| 文件 | 作用 |
|------|------|
| `meta` | 板级元数据：`BOARD_ID=rock5b`、引导方式 `uboot`、内核文件 `Image`、混合分区表（hybrid）、boot 分区 16M、SPL 区域 16M、Supervisor 架构 `aarch64`（机型 `qemuarm-64`） |
| `kernel.config` | 内核配置片段，与官方基础配置合并。包含存储、网络、电源管理芯片（SPI 接口）、HDMI、USB-C、IOMMU、MPP/RGA、Panthor、风扇、NPU 依赖等选项 |
| `patches/linux/` | 内核补丁：上游 ysp 的 `rk3588-fwport-0001..0109`，加本移植自己的 `rock5b-0001`（ASoC 错误日志限速），说明见 [patches/linux/README](patches/linux/README) |
| `uboot.config` | U-Boot 配置片段：LED、NVMe/PCIe/SCSI 支持、Realtek/Gigadevice PHY |
| `uboot-boot.ush` | 生成 `boot.scr` 的脚本：A/B 槽位选择与启动计数、读取 `haos-config.txt` 与 `cmdline.txt`、加载 `rk3588-rock-5b.dtb` 和设备树覆盖、`booti` 启动内核 |
| `cmdline.txt` | 追加到内核命令行的内容：串口控制台 `ttyS2,1500000n8` 和 `tty0` |
| `boot-env.txt` | 写入 boot 分区的 `haos-config.txt`，目前为空 |
| `haos-hook.sh` | 镜像钩子：把 `boot.scr`、DTB、`haos-config.txt`、`cmdline.txt` 放入 boot 分区，并把磁盘镜像压缩为 `.img.xz` |
| `partition-spl-spl.cfg` | 引导区布局：镜像起点 0 处 16M 的 SPL 区域，不进入分区表 |
| `image-spl-spl.cfg` | SPL 区域内容：`u-boot-rockchip.bin` 写在镜像偏移 32 KiB 处 |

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
| 内核 | Linux 6.18.58，LZ4 压缩，位于 A/B 两个 `hassos-kernel` 分区 | `configs/rock5b_defconfig`、`kernel.config` |
| 视频编解码 | RKVENC2（H.264/H.265 编码）、RKVDEC2（H.264/H.265/VP9 解码）、IEP2、AV1 解码，基于 MPP 服务框架 | 补丁系列，内核内置 |
| 2D 加速 | RGA3 x2 + RGA2（`multi_rga`） | 补丁系列，内核内置 |
| IOMMU | Verisilicon IOMMU 提供者和 Rockchip IOMMU | 补丁系列、`CONFIG_ROCKCHIP_IOMMU` |
| NPU | `rknpu.ko`（lurenJBD/rk3588-rknn-core 主线移植版），设备节点是 `/dev/dri` 下的一个 `card*` 和一个 `renderD*`（编号随驱动的加载顺序变化，见「在设备上确认各项功能」），没有 `/dev/rknpu` | [`package/rknpu`](../../../package/rknpu/README)，树外模块 |
| 用户态库 | `librockchip_mpp` 1.1.0、`librga` 1.10.6、`ffmpeg-rockchip` | [`package`](../../../package) |
| GPU | 主线 Panthor 驱动 Mali-G610，不使用 libmali 闭源库；系统不自带 Mesa，由容器提供。驱动编译为模块 `panthor.ko`，原因见下文 | `CONFIG_DRM_PANTHOR=m` |
| 显示 | Rockchip VOP DRM | `CONFIG_DRM_ROCKCHIP` |
| 风扇 | 内核 `pwm-fan` + thermal，直接使用主线 6.18 板级设备树中已有的节点，无需补丁。风扇接口是 2 针 5V DC 接口，由 PWM1（引脚 GPIO0_C0）控制 | `CONFIG_SENSORS_PWM_FAN` 等 |
| 有线网络 | 2.5GbE Realtek RTL8125BG（`r8169`）；驱动请求的固件 `rtl_nic/rtl8125b-2.fw` 由 `BR2_PACKAGE_LINUX_FIRMWARE_RTL_8169` 安装 | `kernel.config`、`configs/rock5b_defconfig` |
| 存储 | eMMC/SD（Synopsys DWC MSHC SDHCI）、M.2 NVMe（PCIe3 x4） | `kernel.config`、`uboot.config` |
| Supervisor | 官方 `hassio` 包，`qemuarm-64` / `aarch64` | `meta`、`configs/rock5b_defconfig` |

补充说明：

- 主线自带的 Rocket NPU 驱动（`CONFIG_DRM_ACCEL_ROCKET`）与 `rknpu.ko` 绑定同一组
  设备树节点，因此 `kernel.config` 显式关闭 Rocket。
- `librknnrt` 是可选包（`BR2_PACKAGE_LIBRKNNRT`），`rock5b_defconfig` 没有启用；
  RKNN 应用所需的运行时库由应用容器自带。
- 无线网卡和蓝牙：`rock5b_defconfig` 带有 `RTL88X2BU`、`RTL8821CU` 驱动和
  Linux 固件包，但没有针对具体网卡型号验证过。

内核补丁系列的来源、更新方法和配置取舍见 [patches/linux/README](patches/linux/README)。

## 构建

完整镜像通过 GitHub Actions 构建（Buildroot 在容器中运行）。日常修改后，
在本地运行单元测试即可：

```bash
python3 -m unittest discover -s .github/tests -v
```

测试覆盖：补丁系列完整且编号有序、`kernel.config` 引用的符号在补丁中有定义、
发布脚本的行为，以及对 MPP 驱动中请求边界检查函数的回归测试
（从补丁中提取源码后编译运行）。

### 两个工作流

| 工作流 | 触发条件 | 作用 | 所需密钥 |
|--------|----------|------|----------|
| [`rock5b-kernel-verify`](../../../../.github/workflows/rock5b-kernel-verify.yml) | 推送到 `rock5b-port`、`dev`、`main`，且改动了板级目录、`rock5b_defconfig` 或该工作流 | 下载内核源码，应用官方和板级补丁，合并配置，检查关键符号，交叉编译 `Image` 和设备树 | 无 |
| [`rock5b-image-build`](../../../../.github/workflows/rock5b-image-build.yml) | 推送到 `rock5b-port`，且改动了 `buildroot-external/**`、该工作流、`.github/scripts/**` 或 `.github/tests/**`；也可手动触发 | 完整的 Buildroot 构建，并发布到 GitHub Releases | 仅 `full` 阶段需要 |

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

仓库里的官方多机型构建工作流 `Builder.yml` 的目标列表也包含 `rock5b`，但它需要
`GH_PAT`、`UPLOAD_TOKEN` 等密钥，本 fork 的 Rock 5B 镜像不通过它构建。

### 通道与上游版本

| 通道 | 启用方式 | 上游版本 | 发布目标 |
|------|----------|----------|----------|
| dev | 默认 | 固定为 `18.5` | `rock5b-dev` 和一个历史版本 |
| stable | 提交信息带 `[release:stable]`，或由 `rock5b-stable-release` 调用 | 官方最新正式版，或 `[upstream:N.N[.N]]` 指定的版本 | `rock5b-stable` 和 `rock5b-<版本>` |

- stable 通道始终执行 `full` 阶段，并需要签名密钥。
- stable 构建前，`sync-rock5b-upstream.py` 会把上游 `green_defconfig` 中的内核和
  U-Boot 版号写入构建树里的 `rock5b_defconfig`（不回写本仓库）。如果上游换了内核
  大版本（例如 6.18 换成 6.20），脚本会报错终止，此时需要先移植补丁系列。
- `rock5b-stable-release` 每 6 小时运行一次（定时任务只在默认分支 `dev` 上生效，
  所以 `dev` 分支上保留了这份工作流的副本），调用 `rock5b-port` 上的构建工作流。
  如果 `rock5b-<版本>` 已包含全部四个文件，则跳过构建。

构建树的组装方式：克隆官方仓库的对应标签，初始化 Buildroot 子模块，把本仓库的
`buildroot-external/` 覆盖上去，构建 `haos-builder` 容器镜像，然后依次执行
`make rock5b_defconfig` 和 `make`。

### 为什么不在本地做完整构建

完整构建需要 Docker、root 权限（容器以 `--privileged` 运行）、交叉工具链和数小时
时间，产物还要用稳定的 RAUC 私钥签名。因此完整镜像只通过 CI 构建，本地只运行
单元测试。需要本地复现时，可以参照 `rock5b-image-build.yml` 的步骤操作，但这条
路径没有验证过。

## 发布与下载

镜像发布在 fork 仓库的 [Releases](https://github.com/kylin7226/HAOS-CN/releases)：

| Release 标签 | 内容 |
|--------------|------|
| `rock5b-dev` | 最新的 dev 镜像，每次 dev 构建覆盖 |
| `rock5b-stable` | 最新的 stable 镜像，每次 stable 构建覆盖 |
| `rock5b-<官方版本>` | 对应官方版本的 stable 镜像，例如 `rock5b-18.5` |
| `v<日期>-rock5b.<run_id>.<attempt>` | 历史版本，每次构建一个，保留旧镜像 |

每个 Release 包含四个文件：

| 文件 | 用途 |
|------|------|
| `haos_rock5b-<版本>.img.xz` | 完整磁盘镜像，用于刷写 |
| `haos_rock5b-<版本>.raucb` | RAUC 升级包，用于在线升级 |
| `SHA256SUMS.rock5b` | 镜像、升级包和 `build-info.txt` 的 SHA-256 校验值 |
| `build-info.txt` | 构建信息：本仓库提交、上游版本、内核和 U-Boot 版本、签名证书指纹 |

版本号的含义：stable 镜像使用官方版本号；dev 镜像为 `<上游版本>.dev<run_id><attempt>`。

Panthor 驱动编译为模块而不是内建在内核里。驱动在初始化显卡时要读取固件
`mali_csffw.bin`（由 `BR2_PACKAGE_LINUX_FIRMWARE_ARM_MALI_CSF` 安装到根文件系统），
而 HAOS 没有 initramfs：内建时驱动在根文件系统挂载之前就初始化，读不到固件，
之后也不会重试，GPU 一直处于未初始化状态。编译为模块后，由 udev 在根文件系统
挂载之后加载。两个工作流会检查该模块确实被编译并安装进了镜像。

## 刷写（步骤未按文档逐条执行）

> 系统已在实机上从 eMMC 启动。但下面的步骤是根据镜像布局配置（`partition-spl-spl.cfg`、
> `image-spl-spl.cfg`、`meta`）推导的，**没有按文档逐条执行过**。首次刷写前请先阅读
> 文末的「验证状态与已知限制」。

1. 从 Releases 下载 `haos_rock5b-<版本>.img.xz`、`SHA256SUMS.rock5b` 和 `build-info.txt`，
   放在同一目录后核对校验值：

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

在线升级使用 `.raucb` 文件，方式与官方 HAOS 相同（通过系统界面的更新提示，或
`ha os update` 命令）。这一步同样没有在实机上验证。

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

- 以 `root` 身份登录，密码为空。系统是精简的 BusyBox：没有 `gzip`，没有 Python，`grep`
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

- `full` 阶段需要两个仓库 Secret：`RAUC_CERTIFICATE`（证书）和
  `RAUC_PRIVATE_KEY`（私钥）。脚本 `prepare-rauc-signing.sh` 在缺少任一项时会直接
  失败，并检查证书剩余有效期不少于 760 天、证书与私钥是否匹配。
- **私钥必须妥善保管，且不能重新生成**：已安装的系统只信任当前证书；换密钥后，
  旧系统将无法通过在线升级安装新镜像，只能重新刷写。
- 私钥只存在于仓库之外的安全位置和 GitHub Secret 中，**不得提交到仓库，也不要
  贴到聊天或日志里**。当前证书的指纹记录在 `build-info.txt` 中。
- 自己的 fork 如果要构建 `full` 阶段，需要自行添加这两个 Secret，并修改
  `rock5b-stable-release.yml` 中的仓库名判断和被调用工作流的路径。

## 维护

### 更新内核补丁系列

按 [patches/linux/README](patches/linux/README) 中的步骤，用上游 ysp 仓库的导出
整体替换 `patches/linux/` 下的补丁，不要混用两次导出的补丁。替换后：

1. 重新核对该系列新增的 Kconfig 符号，更新 `kernel.config`。
2. 在 `.github/workflows/rock5b-kernel-verify.yml` 中更新 `KVER`（如有变化）。
3. 运行单元测试，推送后查看 `rock5b-kernel-verify` 的结果。

### 跟进官方 HAOS 版本

- stable 通道会自动跟进官方最新正式版，无需操作；想指定版本时，在提交信息中写
  `[release:stable] [upstream:N.N[.N]]`。
- dev 通道基于固定版本：需要跟进时，修改 `rock5b-image-build.yml` 中 dev 通道的
  默认上游版本，修改 `rock5b_defconfig` 中的内核和 U-Boot 版本使其与官方对应版本
  一致，并同步 `rock5b-kernel-verify.yml` 中的 `KVER`。
- 官方换了内核大版本时，需要先移植补丁系列（见上一小节）。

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

- 109 个上游补丁和本移植的 1 个补丁能干净地应用到 Linux 6.18.58，与官方全局补丁不冲突。
- `kernel.config` 要求的符号在最终内核配置中生效。
- 内核 `Image`、`rk3588-rock-5b.dtb` 和模块 `panthor.ko` 编译通过。2026-12-08 之前的运行
  在这一项上失败：校验只单独编译 `panthor.ko`，没有编译它依赖的三个模块，所以链接时报
  符号未定义。现已改为编译全部模块，和镜像构建的做法一致；修改后的结果还没有确认。
- 完整镜像构建成功，`rknpu.ko` 和 `panthor.ko` 针对新内核编译并安装到镜像。
- 每个发布镜像的 `build-info.txt` 中记录了签名证书指纹。

### 已在实机上确认

2026-12-07 在 Rock 5B 上通过串口控制台检查了提交 `efcd3a5` 构建的 dev 镜像
（运行编号 `47650467426`，版本 `18.5.dev476504674260001`，从 eMMC 的 A 槽位启动），
确认了以下各项：

- 系统从 eMMC 启动到登录提示符，eMMC 以 HS400 模式工作。
- 2.5GbE 网卡 `enP4p65s0` 完成初始化，链路速率为 2.5Gbps/Full，通过 DHCP 获取地址，
  可以访问外网。
- `ha core info` 返回 Core 版本 `2026.12.0`，机型 `qemuarm-64`，状态为已启动。
- `rknpu.ko` 被自动加载，内核日志显示 NPU 的三个核心已识别。这只说明驱动加载成功，
  不代表 NPU 能运行模型。
- 内核日志显示视频编解码、RGA、AV1 解码、IEP2 和音频编解码器的驱动完成了初始化，
  `/dev/mpp_service`、`/dev/rga`、`/dev/dma_heap` 下的设备节点都已创建。实际编解码没有测试。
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

### 尚未在实机上验证

以下各项都**没有在 Rock 5B 实机上测试过**，使用前请自行确认：

- GPU（Panthor）的实际使用。驱动的加载和初始化已在实机上确认（见上文），在板子上用
  GPU 渲染还没有测试。
- 从 SD 卡和 NVMe 启动。
- 视频编解码（MPP）、2D 加速（RGA）和 NPU 的实际使用。
- 在线升级（RAUC）能否成功。
- 「刷写」一节中的步骤。

### 在设备上确认各项功能

通过串口登录后执行，连接方法见「连接开发板调试」。以下命令都只读取状态，不改动系统。
每一组说明了各种输出分别代表什么。

GPU（需要包含提交 `54a9b7c` 的镜像）：

```
lsmod | grep -E "panthor|gpu_sched|drm_gpuvm|drm_shmem"
dmesg | grep -i -E "panthor|mali"
ls -l /dev/dri
ls -l /dev/dri/by-path
```

- `lsmod` 列出 `panthor`，以及它依赖的 `drm_gpuvm`、`gpu_sched`、`drm_shmem_helper`，说明
  驱动和它依赖的模块都已自动加载。2026-12-08 在镜像 `18.5.dev478572833020001` 上的输出：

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
- 以上两项只说明驱动加载成功，在板子上用 GPU 渲染还没有测试。
- 设备节点（2026-12-08 实测）：`ls -l /dev/dri/by-path` 显示 `card1` 和 `renderD128` 属于
  GPU（`platform-fb000000.gpu`），`card0` 是显示控制器。Panthor 既注册 `card*` 节点，也注册
  `renderD*` 节点。NPU 驱动在 Panthor 之后加载（启动约 4.4 秒时），内核日志中的
  `Initialized rknpu 0.9.8 for rknpu on minor 2` 对应的节点是 `card2`。剩下的 `renderD129`
  在 `by-path` 下没有链接，按排除法属于 NPU，这一点还没有直接核对。
- 节点编号取决于各个驱动的加载顺序。GPU 驱动没有加载的镜像上，NPU 的节点是 `card1` 和
  `renderD128`；GPU 驱动加载之后，NPU 的节点变为 `card2` 和 `renderD129`。所以向容器传递  设备时要把整个 `/dev/dri` 一起传递，不要写死节点的编号。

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
- `card*` 节点只允许 `root` 用户和 `video` 组读写，`renderD*` 节点所有用户都可以读写。
  应用需要在自己的容器里使用 NPU 时，把整个 `/dev/dri` 传递给容器。
- 运行模型还需要用户态运行库 `librknnrt.so`，它不在镜像里，由应用容器自带。

视频编解码与 2D 加速：

```
ls -l /dev/mpp_service /dev/rga /dev/dma_heap
cat /proc/mpp_service/version
cat /sys/kernel/debug/rkrga/driver_version
```

- 两个版本命令分别输出 `6.18-rkvenc-fwport` 和 `RGA multicore Device Driver: v1.3.11`，
  说明两个驱动都已加载。设备节点存在不代表编解码已经可用，实际编解码还没有测试。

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
  （`docs/gotchas.md`）把它列为无害的启动信息。硬件解码本身还没有实测。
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
- 内核补丁系列在 `MPP_CMD_SET_REG_ADDR_OFFSET` 请求被拒绝时不向上返回错误，
  而是记录日志后继续执行，此时任务不含被拒绝的寄存器偏移。
- `rock5b-dev` 中 2026-11-14 和 2026-11-15 的 dev 镜像由临时密钥签名，与当前
  证书不兼容，不要再使用，也不要基于它们做在线升级。
- `rock5b-stable` 和 `rock5b-18.5` 中的镜像是 2026-11-20 从迁移到完整补丁系列
  之前的代码构建的。因为 `rock5b-18.5` 已包含全部文件，官方 18.5 不会被重新构建；
  下一个官方正式版发布时才会用新的补丁系列构建 stable 镜像。
