# 弈境杯主赛道 · CPU 联调包

**第四轮热身赛要求在 2026 年 12 月 30 日北京时间 08:00 前通过官网测试。** 建议 12 月 29 日完成联调。从官网通过到本轮结果公布，服务、端口映射与沙箱都要保持在线。若赛程调整，以[主赛道评测规则](http://competition.jidiai.cn/tracks/1#evaluation-rules)为准。

每队用一个 Delta 账号评分。请确定一名队友负责上线、保存执行编号和确认到期时间。其他队友在本地调试。请勿在项目、聊天、分享的日志或命令行中放入密码和密钥。

## 1. 解压并在本机检查

进入包含本文件和 `cpu_agent` 文件夹的目录。推荐 Python 3.11，运行时只用标准库。包内带组委会公开选手参考模块，来源见 `cpu_agent/ORIGIN.txt`。无需 GPU、外部大模型或模型密钥。

```powershell
python -B cpu_agent/serve_agent.py --check
```

看到 `"status": "ok"`、`"matched": 60` 和 `"scope": "loopback"`，表示校验文件和本机回放成功。它使用一个临时端口，结束后自行退出。正式上线请继续操作。

## 2. 在已有比赛沙箱启动

**网页操作**。用本队账号进入 [Delta Agent Cloud](https://delta-agentcloud.yangtzeailab.com/)，将整个 `cpu_agent` 文件夹上传到比赛 CPU 沙箱的 `/workspace`。在沙箱终端按顺序执行以下命令。若平台会在终端关闭时终止前台程序，请使用下节的后台命令。

```sh
cd /workspace/cpu_agent
python3 -B serve_agent.py --check
python3 -B -u serve_agent.py --host 0.0.0.0 --port 8700 --log-every 1
```

保持程序运行，在另一个沙箱终端执行 `curl -fsS http://127.0.0.1:8700/healthz`。应返回状态 `ok`、协议 `openmd-competition@0.1`、资源组 `cpu`。为 8700 端口创建 Delta 公网映射。已有映射时请复用并核对 `public_url`。

## 3. 也可用 Delta CLI 一次部署

第 2 节和本节选一种即可。以下在本机 PowerShell 的解压目录运行。队友应已按 [Delta CLI 文档](https://github.com/yzailab/delta-infra-cli)安装并登录，先确认沙箱 ID、剩余额度和生命周期。未创建沙箱时，请在 Delta 按赛事可见镜像及配额创建一个 CPU 沙箱。官方示例用 `yjb-competition:latest`、2 核、4 GiB、0 GPU，实际镜像以本队账户为准。

```powershell
delta-cli auth status
delta-cli quota
$sandboxId = Read-Host "本队比赛沙箱 ID"
delta-cli sandbox status $sandboxId
delta-cli sandbox upload $sandboxId --source ./cpu_agent --target /workspace/cpu_agent
delta-cli sandbox run $sandboxId --command 'cd /workspace/cpu_agent && python3 -B serve_agent.py --check' --timeout 60 --format json
```

确认远端检查退出码为 0、`matched` 为 60，再执行以下命令。按本轮预计在线时长、平台限制与可用额度设置后台运行秒数，使用整分钟的秒数。保存返回的 `execution_id`。

```powershell
[int]$seconds = Read-Host "后台服务时限，单位秒"
delta-cli sandbox run-bg $sandboxId --command 'cd /workspace/cpu_agent && python3 -B -u serve_agent.py --host 0.0.0.0 --port 8700 --log-every 1' --timeout $seconds
delta-cli sandbox run $sandboxId --command 'curl -fsS http://127.0.0.1:8700/healthz' --timeout 60 --format json
delta-cli sandbox expose $sandboxId --port 8700
```

**两种时限须分别核对。** `sandbox status` 查看沙箱到期时间。`sandbox extend` 的 `--max-life` 按总分钟数计算，延长沙箱不会自动延长 `run-bg` 的命令时限。官方示例的 3600 秒仅一小时，从前一晚开始通常不够。确认沙箱、服务和映射能持续到本轮结果公布，再到官网发起联调。

## 4. 在官网完成联调

1. 从能访问公网的电脑检查 `public_url` 后附 `/healthz` 的网址。请勿向比赛中的服务手动发送 `/reset`、`/act` 或 `/close`。
2. 在[报名管理](http://competition.jidiai.cn/center)核对审核状态并登记本队 Delta UID。链接使用 HTTP，请通过组委会确认的可信入口处理账号信息，遇到证书警告请先向主办方核实。
3. 进入[赛前连通性测试](http://competition.jidiai.cn/evaluation)。填写 Delta 返回的完整 `public_url`，包含协议和映射端口。去掉探活时附加的 `/healthz`，不要填 `127.0.0.1`、`0.0.0.0` 或模型路由地址。**受理后该地址会保存为全队模型服务 API 地址。**
4. 等待报告显示「通过」，核对 IE-01 的 60 条有效回复和结束通知。记录任务编号、通过时间、沙箱到期时间和后台命令截止时间。地址变化后重新测试。只有官网报告能证明已通过本轮联调。

## 常见情况

| 现象 | 排查方法 |
| --- | --- |
| 校验失败或找不到模块 | 用原压缩包重新解压至新目录，保留 `vendor` 结构。传输时使用二进制原样复制。 |
| 沙箱内探活失败 | 核对上传目录、日志、端口占用和运行时限。用 `delta-cli sandbox logs $sandboxId --execution-id <执行编号>` 查看日志，替换尖括号内整个占位符。 |
| 内部成功，公网失败 | 核对 `--host 0.0.0.0`，映射端口 8700，并用 `delta-cli sandbox exposes $sandboxId` 查看当前映射。 |
| 官网有效回复过少 | 按报告中的阶段和拍号排查日志。若出现 `policy fallback`，服务在该步返回空动作，须核对任务是否与公开接口兼容。 |
| 终端断线或命令超时 | 先用执行编号查原任务、沙箱和映射，确认旧服务状态后再决定是否重启，避免重复部署。 |

[官方 HTTP 示例](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/blob/main/examples/serve_agent_random/README.md) · [比赛镜像指南](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/blob/main/docs/delta-llm-api.md) · [Delta 命令说明](https://github.com/yzailab/delta-infra-cli/blob/main/skills/delta-sandbox/references/commands.md)
