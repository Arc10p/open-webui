# 私有 Open WebUI

普通聊天沿用原生的 OpenAI 兼容连接、用户记忆、聊天历史及账号。新增的「外部会话」
是独立入口，不把上游历史复制到本地，也不会把本地记忆、聊天历史或系统提示发到上游。

## 启动

在仓库根目录运行：

```sh
cp deploy/personal/personal.env.example .env
chmod 600 .env
openssl rand -hex 32
```

将输出填入 `WEBUI_SECRET_KEY`，设置你的管理员邮箱和一个强密码，勿把 `.env` 提交到 Git。
用支持新版 Compose 的 Docker 运行：

```sh
docker compose --env-file .env -f deploy/personal/compose.yaml up -d --build
```

打开 http://localhost:3000 用上述账号登录。默认仅绑定回环地址，不向公网暴露。
在「管理员面板 → 设置 → 连接」添加自己的模型 API；普通会话记忆可在个人设置中开启并验证。
建议用支持原生工具调用的模型；自动后台记忆默认关闭，打开后会产生额外 API 调用。
部署后要定期备份 Compose 的 `data` 卷，别用 `down -v` 做普通更新。

VPS 对外开放时，将域名 DNS 指向 VPS，将 `WEBUI_DOMAIN` 设为该域名，
`WEBUI_URL` 设为对应 HTTPS 地址，`WEBUI_COOKIE_SECURE=true`，再运行：

```sh
docker compose --env-file .env -f deploy/personal/compose.yaml --profile https up -d --build
```

Caddy 需要域名可解析、80/443 可达且没有其他服务占用。手机和电脑访问同一个
HTTPS 域名、登录同一账号。首次初始化后可从 Compose 环境移除启动密码（保留真实账号
和持久卷），应用签名密钥保持稳定。

## Arena：两种功能，不能混为一谈

- **官方 Arena API**：在普通模型连接新增 `https://api.arena.ai/v1`，填你获发的
  API Key。[接口说明](https://platform.arena.ai/docs/api)列出模型、Chat Completions、
  Responses、Messages 等，并未提供 Arena 网页聊天历史读取接口。此模式可以调用
  API 模型，**历史属于 Open WebUI**，用户记忆照常，仅对你的账户有权调用的模型有效。
- **外部会话**：只有你的上游明确提供受授权的有状态会话接口时才启用。
  Arena 网页地址、未公开网页接口、浏览器 Cookie 和普通 OpenAI base URL 都不是兼容上游；
  本项目不运行网页反代，不导入 Arena 网页历史，也不自动请求 Arena 或绕过访问限制。
  未配置上游时入口隐藏；官方 API 可单独使用。

## 外部会话 API 合约

设置 `EXTERNAL_CHAT_API_URL`（HTTPS 根地址，例如你获授权的第三方
API 的 `https://provider.example/v1`）和该上游的 `EXTERNAL_CHAT_API_TOKEN` 后重启。
仅配置的站点所有者管理员可访问。该凭据必须在上游限定于该所有者的会话。
启用后左侧出现「外部会话」。普通会话不能原地转换；用独立入口打开已有上游会话或新建。

| 路径 | 请求体 | 响应 |
| --- | --- | --- |
| GET /sessions | 无 | `{"sessions":[{"id":"s1","title":"我的会话"}]}` |
| POST /sessions | `{}` | 下方会话对象 |
| GET /sessions/s1 | 无 | 下方会话对象 |
| POST /sessions/s1/input | `{"input":"下一条消息"}` | 下方会话对象 |

```json
{"id":"s1","title":"我的会话","status":"idle","messages":[
  {"id":"u1","role":"user","content":"你好"},
  {"id":"a1","role":"assistant","content":"你好。"}
]}
```

`status` 为 `idle`、`running` 或 `failed`。上游处理输入时可以先返回
HTTP 202 和 `running`，网页再读取上游状态。本地没有聊天副本，也不支持
编辑、重试生成、分支、附件或删除上游聊天。发送超时后先刷新上游状态，不会自动重发。
上游应拒绝同一会话的重叠生成（例如返回 409）。响应限 4 MiB，消息最多 2000 条，
首版不做分页；需要更长历史的上游要相应约定缩小返回窗口。

没有可访问的真实 Arena 网页历史 API 时，这个入口只能用符合合约的授权上游。
部署不能把普通 Arena API 当成网页历史接口。
