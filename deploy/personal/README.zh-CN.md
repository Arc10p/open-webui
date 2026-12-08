# 个人 Open WebUI：原生会话接入点

在 Open WebUI 原有的新聊天界面，空白会话可以选择「此会话使用上游」。它仍在同一个聊天窗口、同一侧栏列表，也仍使用原来的 `/c/<id>` 地址。普通聊天照旧走模型 API、原生记忆和本地历史。

选择上游后，会生成一条原生聊天记录，只保存 ID、标题和来源标记。新消息才发给上游，历史、状态、回复都由上游返回。不传本地对话历史、系统提示、记忆、附件或工具。已有会话不原地转换，避免把旧消息送出去。当前上游模式仅文本，不提供重试生成、编辑、分支或切换模型；删除侧栏记录只删本地入口，不在上游删历史。

没有新增菜单或独立页面。这里不包含任何特定网页的反代实现，也不自动访问或登录第三方网站。

## 运行

在仓库根目录运行：

```sh
cp deploy/personal/personal.env.example .env
chmod 600 .env
openssl rand -hex 32
```

将随机值填入 `WEBUI_SECRET_KEY`，首次启动设置管理员邮箱和强密码，不要提交 `.env`。
如还没有上游服务，下方两个变量留空，原有聊天照用，入口不显示。

```sh
docker compose --env-file .env -f deploy/personal/compose.yaml up -d --build
```

默认在 http://localhost:3000 并只绑定回环。VPS 上要给手机、电脑访问，设置 `WEBUI_DOMAIN`、对应的 HTTPS `WEBUI_URL`，把 `WEBUI_COOKIE_SECURE` 设为 true，部署时加 `--profile https`。需要 DNS 和对外 80/443。普通模型供应商在管理员面板配置。备份 Compose 的 `data` 卷，不要用 `down -v` 做常规更新。

## 连接自己的上游

- `EXTERNAL_CHAT_API_URL`：你控制且允许集成的 HTTPS 服务根地址，例如 `https://chat-provider.example/v1`。
- `EXTERNAL_CHAT_API_TOKEN`：上游发给 Open WebUI 服务端的令牌，不会发送给浏览器。
- `EXTERNAL_CHAT_OWNER_EMAIL`：裸进程时需设置为站点所有者管理员邮箱；此 Compose 自动采用 `WEBUI_ADMIN_EMAIL`。只有该登录用户可以发起和读取上游会话。

适配器位于 `backend/open_webui/routers/external_chats.py`，只需把你的服务翻译成两个动作：

| 服务请求 | 含义 |
| --- | --- |
| GET /sessions/{id} | 读取 ID 对应的上游历史和状态；首次尚无上游记录时返回空消息及 `idle`。 |
| POST /sessions/{id}/input | 收到 `{"input":"本轮新消息"}`。首次收到输入时，由你的服务创建并绑定上游会话。 |

`id` 是 Open WebUI 创建的 UUID。服务用它作为稳定键，下游会话 ID 不必等于这个 UUID。接口无需列出会话或预先创建，侧栏列表由 Open WebUI 自己维护。后端带 `Authorization: Bearer …`，不跟随重定向，不转发浏览器 Cookie。

两种动作返回同一种快照，例如：

```json
{"status":"idle","messages":[{"id":"u1","role":"user","content":"你好"},{"id":"a1","role":"assistant","content":"你好。"}]}
```

状态为 `idle`、`running` 或 `failed`。可在接受输入后返回 HTTP 202 和 `running`，客户端轮询读取。对并发重复提交建议返回 409；Open WebUI 不自动重试发送。超时后先刷新并确认消息是否送达。单次快照上限 4 MiB、2000 条消息。

本地验证（环境需安装 FastAPI、aiohttp、httpx、typer 和 uvicorn）：

```sh
python deploy/personal/smoke_external_chats.py
```
