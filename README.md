# Platform 2.0 · 给旧手机选模型，先试部署再跑分

同一款模型，哪台手机放得下？换一台设备，首字延迟会变多少？用内置模拟器先看部署预算，再用真实推理端点比较结果。

*Prototype model placement in the browser, then benchmark real inference endpoints.*

## 直接体验三节点模拟器

只需 Git、Node.js 22 或 24 和 npm。无需手机、模型文件或 API 密钥。

```bash
git clone https://github.com/honny2025/platform-2.0-public.git
cd platform-2.0-public/impl/control-plane/frontend
npm ci
npm run demo
```

进入「手机集群 → 节点与服务 → 模拟节点」，跟着做一轮实验。

| 操作 | 你会看到 |
|---|---|
| 给 SIM-02 部署 0.5B 模型 | 768 MiB 预算余下 43 MiB |
| 停止服务，改为 1.5B | 需要 1322 MiB，超过预算 |
| 把 1.5B 交给 SIM-01 | 部署成功，余下 214 MiB |
| 尝试使用 SIM-03 | 节点离线，任务未执行 |

模拟器只在页面内存中运行。预算包含 256 MiB 固定余量，不能代替真机内存和速度测试。点击「重置演练」恢复初始状态，按 Ctrl+C 停止前端。

## 如何开展真实评测

[控制面](impl/control-plane/)运行 FastAPI、Celery、Vue 3、PostgreSQL 和 Redis。[设备面](impl/device-plane/)使用 Rust 服务端与 Python Agent 管理设备。比较两个模型时，保持提示词、并发数与输出长度一致，分别记录首字延迟和后续每个 token 的耗时。

完整环境需要 Python、Rust、Node.js 和 Docker Compose。Windows 下先安装[后端依赖](impl/control-plane/backend/requirements.txt)，构建设备面控制台，再使用[部署脚本](impl/deploy/windows/)。以下命令从仓库根目录运行。

```powershell
npm --prefix impl/device-plane/web ci
npm --prefix impl/device-plane/web run build
.\impl\deploy\windows\init-env.ps1
.\impl\deploy\windows\start-integrated.ps1 -WithDevicePlane
```

仅在隔离环境使用。目标配置可能保存或回显凭据，只用可撤销的测试密钥。远程主机、模型库和生产配置需自行设置。停止服务使用 `.\impl\deploy\windows\stop-integrated.ps1`。

## 系列项目

[1.0 局域网集群](https://github.com/honny2025/platform1.0-public) · [2.0 模型评测](https://github.com/honny2025/platform-2.0-public) · [3.0 云端管理](https://github.com/honny2025/platform3.0-public)

本仓库为独立源码版。请勿提交本地配置、密钥、设备记录或未脱敏日志。欢迎通过 Issues 分享可复现的测试步骤。

[MIT License](LICENSE)
