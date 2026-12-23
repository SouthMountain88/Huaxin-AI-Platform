# 华芯 AI Platform · V1.1.0-RC2

> 2026-12-22 生产版本 V1.1.0-RC2 已通过负责人正式验收。员工入口 http://192.168.10.100:8080/ 。冻结包、RC5 回退版本及历史证据独立保存。

本目录为独立开发树。候选包不得直接覆盖 current。新维护人先读[交接与版本记录](docs/CHANGELOG.md)、[架构](docs/ARCHITECTURE.md)、[数据库](docs/DATABASE.md)、[容量](docs/CAPACITY_ASSESSMENT.md)、[部署](docs/DEPLOYMENT_GUIDE.md)及[运维](docs/OPERATIONS_GUIDE.md)。业务入口见[员工手册](docs/EMPLOYEE_USER_GUIDE.md)、[管理员手册](docs/ADMIN_USER_GUIDE.md)和[模型 API](docs/API_USAGE_GUIDE.md)。

## Windows 本地开发

1. 使用 Python 3.14、Node 24、npm 11、Chrome、PostgreSQL 17.12、中文字体及 Windows 中文 OCR。仅开发和测试使用本地容器引擎。交接时核对构建机上的 `huaxin-p70:locked` 与 [IMAGE](backend/app/office/conversion.py) 的完整 ID。换机在受控构建机用 `docker image save -o p70.tar huaxin-p70:locked` 导出并校验后在目标机 `docker image load -i p70.tar`。不要把构建镜像上传生产。
2. 开发与测试数据库分别只绑定 127.0.0.1 的 17432 和 17433。现有容器为 huaxin-v11-dev-pg 和 huaxin-v11-test-pg。新机已有本地 postgres:17.12 镜像时，在 backend 中运行 `.\.venv\Scripts\python.exe scripts/init_local.py dev` 与 `.\.venv\Scripts\python.exe scripts/init_local.py test` 可生成隔离库及对应配置，已有库禁止重跑。手动初始化时使用 postgres:17.12，测试容器需标签 huaxin.v11=test 和 postgres 维护角色。分别建立同名非超级用户与其拥有的数据库 huaxin_v11_dev、huaxin_v11_test，允许在各自库创建 schema。用 psql 的交互式密码命令设置各自的随机密码。对两个实例分别准备 backend/.env、backend/.env.test，限制为当前用户读取。文件内第一行 HX_ENV=dev 或 test，第二行形如 `HX_DATABASE_URL=postgresql+psycopg://huaxin_v11_test:<URL编码密码>@127.0.0.1:17433/huaxin_v11_test`。开发环境对应换用 dev 与 17432。不得使用生产凭据。
3. 从项目根执行以下 PowerShell 命令，离线机需预备与锁匹配的 wheel 和 npm 缓存。运行 E2E 前先关闭预览，避免端口和实例锁冲突。

```powershell
Set-Location backend
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -I -B scripts/prepare_fixture.py
.\.venv\Scripts\ruff.exe check .
$env:PYTHONUTF8='1'
$env:HX_ENV='test'
.\.venv\Scripts\python.exe -B -m pytest -q
.\.venv\Scripts\python.exe -B scripts/verify_office_restore.py
Remove-Item Env:HX_ENV
Set-Location ../frontend
npm.cmd ci
npm.cmd ls --all
npm.cmd run test:unit
npm.cmd run build
$env:HX_UI_CAPTURE='memory'
npm.cmd run test:e2e
```

恢复演练先跑 [test_sheets](backend/tests/gateway/test_sheets.py) 或全量 pytest，在本机生成 quality 四格式样件。不要复制业务文件充当测试输入。隔离预览在 frontend 运行 `node tests/preview.mjs`，仅访问 http://127.0.0.1:18283/login 。账号以终端 READY 为准。仅当前 Windows 用户可在私密终端通过 PowerShell 的 ConvertTo-SecureString 读取 .local/ui-preview/manual.dpapi，再用 PSCredential.GetNetworkCredential() 本地取出。结束时在项目根创建 .local/ui-preview/stop 并等待正常清理。预览模型为模拟服务。

## 修改路径

网页交互从 frontend/src 及 tests/e2e 入手。管理鉴权位于 backend/app/control，推理入口位于 app/gateway，办公任务从 app/office/routing.py 到 pipeline.py。改表只新增 Alembic 迁移，同时更新备份校验和恢复演练。改工具应覆盖权限、取消、额度、文件回读和旧版本保护。不要在测试中启动 performance 下的真实负载程序。未获新的真实模型预算时保持离线。

## 本次源码交付布局

本目录只含源码与维护文档，完整制品另存于工程根目录 V1.1/release/V1.1.0-RC2，回退制品位于 release/P5-FINAL-RC5。开发验证请复制源码到临时工作区；运行 verify_linux.py 时将已核验的 RC2 制品放在该工作区 release/V1.1.0-RC2，运行 build_runtime.py 时将 RC5 制品放在工作区的上一级 release/P5-FINAL-RC5。不要在正式封存目录运行打包脚本。新建开发环境时先建立 venv、安装锁定依赖，再运行 init_local.py。Windows 找不到 py 启动器时使用已安装的 Python 3.14 可执行文件。

运维交接目录单独保存生产升级、断点续验及保护性回退工具的原始相对布局。实际升级与回退均需独立授权；历史一次性入口绑定旧数据版本、路径和快照，复用前须核实在线状态。正式员工手册与练习素材存放在工程根目录“正式交付”。
