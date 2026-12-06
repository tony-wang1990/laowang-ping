# ping.199060.xyz — 多地服务器延迟与流媒体/AI解锁在线检测站（v0.2）

公开免费检测站。演示站：https://ping.199060.xyz

前端展示 4 节点延迟检测结果与 4 节点 × 6 服务流媒体/AI 解锁检测结果（均 60 秒后台缓存，打开即有数据）。

## 节点

| 节点 | 地区 | IP | 拨测方式 |
|---|---|---|---|
| rn-los-angeles | 洛杉矶 RackNerd（主服） | 67.215.229.127 | 远程 :38087（/opt/probe/probe.py） |
| cloudnium-la | 洛杉矶 Cloudnium | 107.150.7.116 | 本容器内直测（本站运行于此） |
| oracle-phoenix | 凤凰城 Oracle | 141.148.134.234 | 远程 :38087 |
| oracle-zurich | 苏黎世 Oracle | 144.24.244.35 | 远程 :38087 |

凤凰城/苏黎世的 :38087 早已部署（systemd 自启，白名单目标，不接受用户指定目标）。
RN 的 :38087 于 2026-12-05 随本站骨架补部署（同一份 probe.py）。

## 本地运行

```bash
docker build -t ping-site:0.1 .
docker run -d --name ping-site --restart unless-stopped -p 38105:8000 ping-site:0.1
curl -s http://127.0.0.1:38105/healthz
curl -s http://127.0.0.1:38105/api/ping | head -c 600
```

## 接口

- `GET /` — 前端页面
- `GET /healthz` — `{"ok": true}`
- `GET /api/ping` — 4 节点到 7 个白名单目标的 TCP 连接延迟 JSON（60 秒后台缓存，`?fresh=1` 强制现测）
- `GET /api/unlock` — 4 节点 × 6 服务解锁检测 JSON（ChatGPT / Claude / Gemini / Netflix / Disney+ / Spotify，状态 ok/blocked/unknown；60 秒后台缓存，`?fresh=1` 强制现测）

解锁检测方法：各节点出口 IP 对 6 个服务做匿名 HTTPS GET（IPv4-only，浏览器 UA，8 秒超时），按状态码与正文关键词分类（403/451 或含地区限制提示词 → blocked；人机验证页/超时 → unknown；200 且无拦截词 → ok）。只做可达性信号，不代表完整播放/订阅可用。

## 部署（LA-1，已上线）

容器 `ping-site`，宿主机端口 `:38105` → 容器 `8000`。公网入口：

- DNS：A 记录 `ping.199060.xyz` → `67.215.229.127`（DNS-only）
- NPM：新增 Proxy Host，域名 `ping.199060.xyz`，转发到 `107.150.7.116:38105`，Let's Encrypt 证书，Force SSL + HTTP/2
- 验证：`https://ping.199060.xyz` 返回 200

## 底部链接

- GitHub：https://github.com/tony-wang1990/laowang-ping
- RackNerd 返佣：https://my.racknerd.com/aff.php?aff=22806

## 待做

1. 前端美化/深色模式、历史延迟曲线（可选）

## 已完成

- 2026-12-05：独立仓库 laowang-ping 建仓，代码推送完成；2026-12-06 页脚换仓库直链随 LA-1 容器重建上线

- 2026-12-05：DNS + NPM 绑定上线（ping.199060.xyz → RN NPM → LA-1 :38105，HTTPS 200）
- 2026-12-05：流媒体/AI 解锁真实检测上线（4 节点 × 6 服务；probe.py 增加 GET /unlock，IPv4-only；苏黎世 IPv6 出口不通曾导致 /unlock 挂起 25 秒以上，已用 IPv4-only 修复，现 1 秒左右返回）
