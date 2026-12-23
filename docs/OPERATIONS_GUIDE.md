# 运维与恢复

> 2026-12-22 最终切换前快照 hx-20261222T082954Z，升级后快照 hx-20261222T083027Z。配置、数据库及附件的本机第二物理盘副本分别在 /var/backups/hx-v11-rc2-final-before、/var/backups/hx-v11-rc2-final-after。升级前保护目录 /data/huaxin/backups/before/v11-rc2-final。日常定时备份继续写 /data/huaxin/backups。回退前必须停写、排空、保存最新业务增量，核对数据库和附件版本后再恢复；离机备份仍待落实。

## 运行检查

- 先确认当前版本和数据库版本，区分 RC5 与候选。检查 `systemctl is-active hx-platform-{api,gateway,monitor,web,postgres} hx-platform-backup.timer` 和 `systemctl list-timers hx-platform-backup.timer`。单元全名均加 hx-platform- 前缀。监控不可用时显示未采集，不能替代模型和 Gateway 健康检查。
- 查看 `journalctl -u hx-platform-gateway -u hx-platform-api --since today --no-pager`。由请求标识、任务状态、request_ids、用量来源和预留追溯。不得输出问答、Cookie、Key、文件正文或模型凭据。限流先区分图片解码、办公排队、授权配额和上游模型，避免直接提高并发。不得重放计量未知请求。
- 转换服务查 `systemctl show hx-v11-office.socket -p ActiveState -p NConnections -p NAccepted -p NRefused` 及 `journalctl -u 'hx-v11-office@*' -n 30 --no-pager`。空闲时应为零连接，模板实例随连接退出。先看超时、断连、进程退出及内存峰值，检查单元的私有临时目录和可执行位。不可用时暂停转换任务，禁止退回无隔离的 soffice。单独停用转换服务须在空闲后停止 socket，不影响模型。
- 每日检查 /data 和 inode、private、tmp、backups、日志和上次 verified.json。在线附件跟随会话删除，审计和用量有独立保留期，备份按快照到期清理。任务私有目录正常结束清理，异常残留在独占启动时清扫。遇到磁盘不足先停写并核对数据库引用和运行进程，不按时间批量删 private。保留故障文件时限制访问。
- HTTP 仅在受控内网使用，Host、Origin、CSRF、HttpOnly、SameSite 与实名审批都要保留。禁止把不受信网络或共享代理源加入允许范围。授权变更后用受控测试账号复核。严禁传递离职人员密码。

## 停写联合备份

只在已获授权的维护窗口操作。排空任务，暂时停止平台写入者，保留 PostgreSQL 17 服务。核对当前脚本、磁盘余量和 timer 不冲突。以 root 运行当前版本自带的 [backup.py](../deploy/production/backup.py)，不要将候选代码提前复制进 RC5。

```bash
V=/data/huaxin/current
LD_LIBRARY_PATH="$V/rt/lib" "$V/rt/bin/python3.12" -I -B "$V/backup.py"
```

脚本用 hxpg peer 身份导出自定义格式 dump，在随机隔离库恢复并核验后移除演练库，按恢复库引用复制 private，核对文件名、摘要和字节数。检查快照内 platform.dump、private/ 和 verified.json 的 revision、counts、files、dump、verified。只有全部成功才由 .part 转正。候选按至少最近 7 份、其余满 30 天才可清理。未完成目录须人工复核。不要把同盘自动快照当作容灾副本。应加密另存异盘并单独保留版本包、受控配置、属主权限和密钥恢复途径。升级前的副本必须独立保护，不受自动清理影响。

## 恢复与回退顺序

1. 发现迁移、鉴权、计量、转换或兼容异常即关闭新流量并排空，暂停备份 timer，保留日志和故障副本。区分是否已有真实业务写入。禁止直接 downgrade 删除办公表。
2. 迁移前异常且业务库未变时，恢复原 current、服务环境和平台代理配置即可。若已迁移，先检查两套快照和对应版本。若已恢复对外写入，先保全新增数据及撤销记录，确定差异补录和恢复点，经负责人确认才可回切，不能覆盖掉新写入。
3. 在隔离的 PostgreSQL 17 环境准备相同角色、编码和权限，使用匹配版本的 pg_restore，带 --exit-on-error 恢复至全新空库，禁止对在线库使用 --clean。核对表数、迁移号、授权、审批、会话、旧 Key、用量、审计和有效管理员。文件同步到新的私有目录，恢复 hxapp 所有权，逐项复算摘要并核对版本链。0003 应有 17 表，0006 应有 19 表。检查关联资产路径、下载和离岗账号撤销。
4. 全程保持应用停写。在原集群恢复时使用独立新库名，断开平台连接后由数据库管理员保留故障库名，将验证通过的库改为 hxplatform，将对应 private 同盘换入并保留原目录。按原记录切回 RC5 软链和代理配置，复核代理语法。不要更换 PGDATA 大版本，不要触碰模型服务或原 8000。
5. 先恢复 monitor、api、gateway，再恢复 web，核对登录、已有聊天、附件、Key、用量、旧服务 PID。成功后恢复 timer 和流量，记录恢复点、实际停写时长及未恢复内容。RC5 不依赖转换 socket，空闲时可停用。备份恢复实际耗时和可接受数据损失需在维护窗口前与负责人确认。

## 交接事项

由接任人独立演练本地测试、备份恢复、版本校验和应急停写。IT 交接具名 SSH 权限、构建机离线依赖、模型维护联系人、备份保管位置、告警和变更记录。不要在工单或源码中写密码。开发库 .env 和 .env.test 只在原机受限保存，换机使用独立库及新凭据。

## 平台服务控制与值班交接

维护前先确认窗口、关闭平台新流量、排空办公任务、模型请求及计量预留。仅在窗口内依次停止 hx-platform-web、hx-platform-gateway、hx-platform-api、hx-platform-monitor（systemctl stop）；数据库通常保持运行。恢复时确认 hx-platform-postgres 与 hx-v11-office.socket 为 active，先启动 monitor、api、gateway，检查就绪，再启动 web。单服务重启用 systemctl restart 加对应平台单元全名，须评估在途请求。核对内网 /login、三个模型本机 /health、备份 timer 和系统日志。原 8000 及 huaxin-ai 模型单元独立管理。

生产主机及平台管理员分别经 IT 授权具名账号；通过公司密码库或受控交接渠道移交紧急恢复权限，验证新管理员可登录且能审计，再撤销离岗人员权限。升级副本位于同机两块物理盘，离机容灾仍待 IT 落实并进行独立恢复演练。
