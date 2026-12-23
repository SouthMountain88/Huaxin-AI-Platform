# 系统架构

> 2026-12-22 生产运行 V1.1.0-RC2。独立入口绑定 192.168.10.100:8080，管理 API 与 Gateway 使用回环端口 18582、18580。办公转换使用 /run/hx-v11-office.sock，套接字已启用开机启动。


## 一次请求经过哪些服务

```mermaid
flowchart LR
  Browser["浏览器"] --> Site["同源入口"]
  Client["内部 API 客户端"] --> Site
  Site --> UI["Vue 静态资源"]
  Site --> Control["管理 API"]
  Site --> Gateway["单 Worker Gateway"]
  Control --> DB[("PostgreSQL")]
  Control --> Monitor["资源采集器"]
  Monitor --> DB
  Gateway --> DB
  Gateway --> Files["私有附件"]
  Gateway --> LLM["千问 8010"]
  Gateway --> Embed["向量 8001"]
  Gateway --> Rank["重排 8002"]
```

前端使用 Vue、Pinia、Element Plus、ECharts 和本地 HIMC 资源。管理 API 负责会话与 CSRF、注册审核、用户及 Key 授权、指标查询。管理员登录后按身份启动一个 30 秒轮询，导航和审批按钮共享未筛选总数。退出时清空并取消请求。员工没有该接口权限。

Gateway 接收网页会话或 Bearer Key，按账号有效性、角色边界、模型和 Key 授权交集准入。员工仅可获授权使用 qwen3.8-27b。开发者须显式获得额外模型权限。服务账号单独计量。静态路由与模型能力启动校验，动态限制来自系统、用户、Key 和模型配置。详见 [数据设计](DATABASE.md)。

## 资源和失败边界

单进程、单 Uvicorn Worker 使用 asyncio 服务多个请求，进程内并发控制与实例租约共同工作。不能直接增加 Worker 或多实例。单实例退出期间入口不可用。数据库或租约不可靠时应拒绝新增推理，恢复后复查遗留请求、计量和在途占用。

文本、图片和文件先按各自限制检查。图片由有界解码池处理，排队可撤销，底层工作完成后回收槽位。文档本地解析，扫描页优先 OCR。模型模板、问题、历史窗口、选中内容、图像和输出共用上下文。长文档先定位和选段，全文任务确认后分批，子请求分别计量。

请求先登记与预留，再调用上游。SSE 逐事件传输，断开、超时与异常都需收尾。只有可信 usage 标 actual，可靠估算标 estimated，其余 unknown。保留已知分项，预留不能充当实耗。状态与日汇总在结算时核对，异常排查见 [运维](OPERATIONS_GUIDE.md)。

## 代码边界

- [管理服务](../backend/app/main.py)、[注册事务](../backend/app/control/registration.py)、[入口和生命周期](../backend/app/gateway/main.py)。
- [历史与私有存储](../backend/app/gateway/history.py)、[解码](../backend/app/gateway/decode.py)、[采集服务](../backend/app/monitor/service.py)。
- [前端入口](../frontend/src/main.ts)、[待办状态](../frontend/src/pending.ts)、[品牌资源](../frontend/public/brand/himc.png)。
- 本机控制服务 18282、Gateway 18280、Mock 上游 18210，前端 18283。真实入口规划见 [部署](DEPLOYMENT_GUIDE.md)。禁止把本机模拟路由或临时转发配置直接用于部署。

## V1.1 隔离开发分支

[办公基础设施](../backend/app/office/) 随本地 Gateway 启动，复用数据库、会话授权和私有存储。工具仅在明确的办公路由下运行。单实例租约保护恢复与清扫，后台线程管理固定子进程，不在模型事件循环上生成文件。配置见 [office.json](../backend/configs/office.json)。开发与测试库分别使用 17432、17433，禁止接入 RC5 生产库。

### 办公入口

[请求绑定](../backend/app/office/routing.py) 核实本人会话和输入。有明确操作才进入 [顺序执行器](../backend/app/office/pipeline.py)。[规划调用](../backend/app/office/planner.py) 复用网页 Gateway 的请求处理、授权、计量和取消，在同一 asyncio 循环内使用内部 Request，避免回环 HTTP 或单独推理客户端。原始会话凭证只在内存中传递。文件 I/O 和计算使用受限的[子进程工具](../backend/app/office/rendering.py)。[使用说明](EMPLOYEE_USER_GUIDE.md)。

生产转换使用私有 Unix 套接字与 systemd 按连接隔离，应用不持有 root 权限或容器控制权。输入仅允许受控文件字节，不接收主机路径、命令或目标 URL。渲染后由工具回读校验，入库后才允许通过本人会话下载。模型停留在内容规划和表达层，统计数据由确定性程序计算。
