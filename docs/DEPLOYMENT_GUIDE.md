# V1.1.0-RC2 部署与升级指南

> 2026-12-22 生产指针 /data/huaxin/current 指向 releases/V1.1.0-RC2。当前运行的平台代理配置位于 /etc/hx-platform-rc5/nginx.conf。套接字、平台常驻服务和备份定时器均已启用。维护时保留既有 Host 和内网来源限制。


仅用于现有 x86_64 Ubuntu 内网环境。后续变更须另获维护窗口和回退负责人确认。

新版本预装后，以应用身份核对版本目录 ui/brand/himc.png 可读，按正式目录布局运行有品牌封面和逐页讲稿的多页渲染验收。历史 RC5 升级以当时在线 RC5 为源制作快照；后续升级必须从届时在线版本重新制作快照，核验私有文件和恢复后的数据库。

## 交付物与隔离运行时

- 从独立核准记录核对 SHA256SUMS 自身摘要，在候选目录执行 `sha256sum -c SHA256SUMS`。source.zip 包含维护源码、自动化测试与工具，不应上传应用目录。web.zip 解到新版本 ui/，linux-app.zip 解到新版本根，runtime.tar.gz 解到同一根，保留 rt/、fonts/、许可证和可执行位。linux.lock 描述 Linux 依赖。禁止解到已有版本或沿用本机虚拟环境。
- 数据盘使用 /data/huaxin。版本目录 releases/V1.1.0-RC2，current 仅为版本指针。pgsql/17、private、tmp、log、backups 不随版本切换。PostgreSQL 17.12 运行时只访问 17 的数据目录。不重建集群、不初始化既有账号。版本目录由 root 拥有，目录 755，代码只读，运行身份 hxapp、hxpg、hxweb 分开。配置 /etc/huaxin/platform 和原代理目录受限，禁止向 hxapp 授予服务管理或容器权限。
- office-root.tar.gz 为独立文件系统，包含 LibreOffice 26.8.3.1、Noto CJK、Python 和对应库。中文字体保留 Debian fonts-noto-cjk/copyright 和 [Noto Sans SC 许可](https://raw.githubusercontent.com/google/fonts/main/ofl/notosanssc/OFL.txt)，按 SIL OFL 1.1 原样随软件交付。保留各组件版权、许可及对应源码获取渠道。不得单售字体。若向组织外分发，先审核各组件再分发义务。
- 已装主机不重跑 stage.py。新主机需已有 hxapp、systemd、cgroup v2、x86_64、/data 和受信 SSH 主机记录。源码还原后将完整制品目录放入 release/V1.1.0-RC2，复核 [stage.py](../deploy/office/stage.py) 的固定目标和 [安装脚本](../deploy/office/install.sh)。安装只创建 /data/hx-v11-office、hxconvert 系统身份、独立 socket 及模板服务。首次安装中断后先核对现有文件，禁止覆盖式重装。[recheck.py](../deploy/office/recheck.py) 会更新独立 worker，只在核对摘要且转换空闲时使用。
- 连接仅限本机 hxapp 的 /run/hx-v11-office.sock，0600。systemd 按连接创建隔离根、专用空白临时盘和私有网络，只允许 AF_UNIX，禁止提权，无 GPU、业务数据和宿主目录挂载。使用 systemd 自身挂载隔离，不叠加 bwrap。CPUQuota 200%，可见 CPU 亲和性上限 2，内存 1 GiB，交换 0，进程 100，临时盘 256 MiB。输入帧等待 5 秒，转换 26 秒，单元 35 秒硬截止，停止宽限 2 秒。只接受 W、P、X 三种固定类型，实际产品通过套接字转换演示文档和重算工作簿，Word 转换用作环境探针。不要给员工开放该套接字。

## 放行前核实

1. 记录原 current 绝对目标、原配置与 systemd 单元、数据库版本、服务 PID、8000 未授权响应、三个模型健康、五图参数与磁盘余量。核对 OS 字体与离线环境字体的区别，不能假定宿主机有中文字体。独立转换 socket 在验收期间曾启用开机启动。升级前核验 `systemctl is-enabled hx-v11-office.socket` 与运行状态，并通过探针。检查挂载允许执行。检查私有目录、PostgreSQL peer 认证与日志权限。
2. 完整备份原代理和服务环境。比对 [代理配置](../deploy/production/nginx.conf) 及 [Host 映射](../deploy/production/lan_http.py) 和 IT 当前批准的名单。不以转发头扩大准入。仅绑定 192.168.10.100:8080，保留来源内网限制，不配置公网映射。HTTP 无传输加密。入口应经过受信局域网，跨网络须先实施受控加密。若现网 Host 有差异，先调整并单独验证。保留单实例 API 18582、Gateway 18580、监控和数据库 Unix socket。Nginx 需 http_sub_module 和 mime.types。检查 gateway 服务本身可访问 /run/hx-v11-office.sock，环境包含 HX_CONVERSATION_DIR=/data/huaxin/private、TMPDIR=/data/huaxin/tmp、LD_LIBRARY_PATH=/data/huaxin/current/rt/lib、OCR 路径与可执行 PATH。禁止沿用 RC5 的 Cookie 重写和旧静态脚本注入。
3. 在维护窗口阻止新请求，排空在途聊天、后台任务和预留。暂停平台备份 timer，停止独立 hx-platform-web、gateway、api、monitor 四个单元，保持数据库、原 nginx、8000、模型运行。确认无备份服务正在运行。执行[停写联合备份和恢复验证](OPERATIONS_GUIDE.md)，将核验通过的升级前副本及配置另存受控异盘。未验证成功必须停止。

## 迁移与切换

以下仅记录已完成的 RC5 → RC2 升级。其起点为 hxplatform、17 表、0003。当前生产为 19 表、0006；以后升级先核实在线版本并单独演练目标迁移。先按实际路径检查 systemd 的 ExecStart 和运行环境。不要将 current 指向新目录再做迁移。

```bash
set -eu
D=/data/huaxin
V=$D/releases/V1.1.0-RC2
test -L "$D/current"
readlink -f "$D/current"
cd "$V"
runuser -u hxpg -- env LD_LIBRARY_PATH="$V/rt/lib" "$V/rt/bin/python3.12" -I -B serve.py migrate
```

确认输出 20261221_0006、19 表及无待迁移变更，逐一比对旧账号、审批、配额、授权、会话、附件和账本。保留旧数据库进程和旧版本文件，核实新旧 PostgreSQL 运行时一致。以同目录新软链和 `mv -T` 原子替换 current。备份实际生效的独立代理配置后，将候选 nginx.conf 按原属主权限置入独立平台配置位置，使用 `runuser -u hxweb -- nginx -t -p /data/huaxin/nginx/ -c /etc/hx-platform-rc5/nginx.conf -e stderr` 复核，以实际单元路径为准。不要改系统 nginx。

在授权窗口内启用 `systemctl enable --now hx-v11-office.socket`，依次启动 monitor、api、gateway，检查就绪，再启动 web。新 Cookie hx_v11_http 要求重新登录。先限制验收人员范围，检查跨用户隔离、审批、登录撤销、聊天 SSE、旧附件、四格式下载与版本、中文、计量、取消、旧入口及已有服务 PID。真实调用另核额度。验证完成再恢复备份计时器、完成新版本联合备份并恢复流量。**出现不一致立即维持停写，按运维指南回退。**


## 受控制品复建

已封存目录只读。新版本先在独立树统一替换 deploy 下构建脚本中的候选号。运行 [构建转换环境](../deploy/build_office.py) 需要本地固定镜像，重新构建后将新摘要与 [stage.py](../deploy/office/stage.py) 的预期值核对并重新验证。不得用跳过校验的办法复用不同文件。镜像源和软件包状态见包内 var/lib/dpkg/status 与 usr/share/doc。保留镜像 ID 及可信副本。

[构建应用运行时](../deploy/build_runtime.py) 需要同级工程外 release/P5-FINAL-RC5 原始 linux-x86_64.zip、linux.lock 与 SHA256SUMS，当前虚拟环境中固定版本的 XlsxWriter、Windows Fonts 里的 NotoSansSC-VF.ttf 和新版本目录的 OFL.txt。RC5 原始包仅为构建输入。若使用已核验的离线运行包，无需旧工程。前端构建后在 backend 用 .venv 的 Python 运行 ../deploy/package.py，再执行 [verify_linux.py](../deploy/verify_linux.py)。后者只在本地无网络、临时文件系统的容器内运行，数据库为一次性 PostgreSQL。所有检查通过后在未封存的新目录运行 ../deploy/package.py --seal，使用独立工具逐项复核 SHA256SUMS。交付源码不含环境文件、业务数据及历史样件。开发者先按 README 准备合成输入。

生产升级工作站的封存工具在工程根目录“运维交接”。如需审查脚本，保留其 .local/upgrade78rc2、.local/upgrade78rc2resume 与 deploy/production 的相对路径。历史脚本还假定同一工作区有 V1.1/release/V1.1.0-RC2；应在隔离副本复原布局，先审阅前置条件。RC5 回退必须先保全新增业务数据。
