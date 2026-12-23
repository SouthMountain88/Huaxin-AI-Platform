# 模型 API 接入

> 2026-12-22 正式模型 API 基址 http://192.168.10.100:8080/v1 。既有 Key 和模型权限已随原表核对。原 8000 保留独立鉴权。网页办公任务沿用登录会话与 CSRF 校验。

仅使用获准的内网 Base URL，包含 /v1。本机隔离模拟地址为 http://127.0.0.1:18280/v1。原 8000 使用独立鉴权，不能直接替换平台入口。以安全方式设置 HUAXIN_BASE_URL 与 HUAXIN_API_KEY，禁止提交到源码、日志或浏览器前端。请求采用 JSON 和 Authorization Bearer。

| 方法及相对路径 | 模型 | 要点 |
|---|---|---|
| GET /models | 当前 Key | 查看授权模型 |
| POST /chat/completions | qwen3.8-27b | messages、max_tokens、stream、temperature、top_p。深度思考通过 chat_template_kwargs.enable_thinking 控制 |
| POST /embeddings | qwen3-embedding-4b | input 为文本或文本列表，按 index 关联，实测维度 2560 |
| POST /rerank | qwen3-reranker-0.6b | query、documents、top_n，结果按原候选 index 和 relevance_score 解释 |

普通员工只可调用已授权千问。开发者和服务身份须获得对应模型与 Key 授权。API 不自动继承网页会话。以下示例仅在有权限的环境手动运行，无自动重试。

## Python SDK

```python
import os
from openai import OpenAI

client = OpenAI(api_key=os.environ["HUAXIN_API_KEY"],
                base_url=os.environ["HUAXIN_BASE_URL"], max_retries=0)
stream = client.chat.completions.create(
    model="qwen3.8-27b", messages=[{"role":"user","content":"说明什么是并发"}],
    stream=True, stream_options={"include_usage":True}, max_tokens=128,
    extra_body={"chat_template_kwargs":{"enable_thinking":False}})
for event in stream:
    if event.choices:
        print(event.choices[0].delta.content or "", end="")
    if event.usage is not None:
        print(event.usage.total_tokens)
```

## HTTPX

```python
import httpx, os
with httpx.Client(base_url=os.environ["HUAXIN_BASE_URL"].rstrip("/") + "/",
                  headers={"Authorization":"Bearer " + os.environ["HUAXIN_API_KEY"]},
                  timeout=45, trust_env=False) as c:
    vectors = c.post("embeddings", json={"model":"qwen3-embedding-4b",
                     "input":["设备维护","工单流转"]}).raise_for_status().json()
    ranked = c.post("rerank", json={"model":"qwen3-reranker-0.6b",
                    "query":"工单", "documents":["设备维护","工单流转"],
                    "top_n":1}).raise_for_status().json()
```

## cURL（Bash）

```bash
printf 'Authorization: Bearer %s\n' "$HUAXIN_API_KEY" | curl --fail-with-body -sS -H @- "$HUAXIN_BASE_URL/models"
```

## 视觉与错误处理

在原生视觉已启用时，把用户消息 content 改为部件数组。将占位符替换为本地静态图像的完整 Base64。

```json
[{"type":"text","text":"箭头指向哪里？"},{"type":"image_url","image_url":{"url":"data:image/png;base64,<BASE64>"}}]
```

真实五图配置整次最多 5 张，单图 PNG、JPEG 或 WEBP，解码字节最多 680,000，像素上限 1600 万。不接受远程 URL、文件路径、动画和伪造格式。普通文本上限 65,536 字节且受更低策略约束，图片传输、网页上传和模型上下文是不同预算。模型模板及视觉输入计入 16,384 总上下文，不能用 Base64 长度代替 Token。

SSE 逐事件消费到 [DONE]，最终 usage 可能随空 choices 到达。中断后查询平台调用明细，不能仅凭客户端超时重发。重排按实际送评数记录，top_n 只是返回数量。401 检查凭据，403 核对角色和授权，413 检查体积，400 或 422 核对协议及上下文，429 区分预算、解码和上游拥塞，5xx 保留请求编号交运维。

## 接口边界

内网入口为 http://192.168.10.100:8080/v1 ，仅用于受控内网。HTTP 不加密 Bearer Key。办公任务使用同源网页会话及现有授权，不属于模型 Key 的通用工具执行 API。查询实现见 [Gateway](../backend/app/gateway/main.py) 和 [办公服务](../backend/app/office/service.py)。不得将其他用户的文件 ID 当作授权。
