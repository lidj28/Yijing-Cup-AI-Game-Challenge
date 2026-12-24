# 弈境杯比赛仓库

首届弈境杯主赛道「多智能体协同决策」的 CPU 参赛服务、测试与部署指南。程序提供 HTTP 和 JSONL 两种入口。决策部分调用[组委会公开的 adaptive 参考策略](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/tree/441ebcbda3c5b98ffbabceca46dbba35446e77d1)，本仓库实现服务接入、状态隔离、动作检查、测试与打包。运行时使用 Python 标准库及随包选手依赖，无需模型密钥。

## 只负责上线

从队内取得 `yijingbei-cpu.zip` 和校验值，在新目录解压，进入包含 `cpu_agent` 的目录运行下列命令。

```sh
python -B cpu_agent/serve_agent.py --check
```

确认显示 `"status": "ok"` 和 `"matched": 60` 后，按[部署与联调指南](docs/deploy.md)上传整个 `cpu_agent` 目录。线上比赛需要在沙箱监听 `0.0.0.0:8700`，队内后台进程、映射和沙箱时限都要覆盖评测期。

**目标热身赛为 2026 年 12 月 30 日。** 按[官网评测规则](http://competition.jidiai.cn/tracks/1#evaluation-rules)，应在当日北京时间 08:00 前通过[赛前连通性测试](http://competition.jidiai.cn/evaluation)。本机自检只能证明包内文件和本机回环请求正常。请以官网「通过」报告确认联调结果，保持服务在线至本轮结果公布。

## 从公开源码搭建

以下命令在本仓库的 `codex/cpu-warmup` 分支根目录运行。开发与仿真推荐 Python 3.11。官方仓库必须放在 `official` 目录，使用下面的固定版本。首次搭建需要联网获取官方仓库和仿真依赖。

```sh
git clone https://github.com/yijingbei/demo-of-Yijingbei-Competition-.git official
git -C official checkout --detach 441ebcbda3c5b98ffbabceca46dbba35446e77d1
```

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r official/requirements-lock.txt
& $py -X utf8 official/check_environment.py
& $py -X utf8 -B tools/prepare_fixture.py
& $py -X utf8 -B -m unittest discover -s tests -v
& $py -X utf8 -B tools/build.py
& $py -E -S -B tools/check_pack.py
```

**Linux**

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r official/requirements-lock.txt
python -X utf8 official/check_environment.py
python -X utf8 -B tools/prepare_fixture.py
python -X utf8 -B -m unittest discover -s tests -v
python -X utf8 -B tools/build.py
python -E -S -B tools/check_pack.py
```

每步通过后再执行下一步。`prepare_fixture.py` 会在本机运行一次 IE-01 的 64 步限步仿真，只保留前 60 个选手请求与参考回复用于回归测试。赛时决策不读取样本。构建产物为 `release/yijingbei-cpu.zip`、配套 SHA-256 和可直接上传的 `release/cpu_agent`。上游选手模块受 [15 个文件摘要](tools/reference.sha256)约束。

## 开发与测试入口

| 入口 | 用途 |
| --- | --- |
| [player/arena.py](player/arena.py) | 按公开简报选择策略，按对局和控制器隔离状态，处理立即重试与关局 |
| [player/serve_agent.py](player/serve_agent.py) | 提供 `GET /healthz` 和 `POST /reset`、`/act`、`/close`，默认仅监听本机 |
| [本地仿真](tools/bench.py) | 使用原版离线裁判，分别检查本地 HTTP、JSONL 和参考策略 |
| [连续服务测试](tools/soak.py) | 通过回环地址验证独立进程的并发、重试和会话清理 |
| [整局 HTTP 回放](tools/http_replay.py) | 单个服务进程逐局核对公开请求、回复和结束通知。Linux 可限定进程使用的逻辑 CPU 数 |
| [复现指南](docs/reproduce.md) · [验收说明](docs/review.md) | 分组比较、超时复核、逐拍校验和报告解读 |

构建成功后，用下面的命令检查固定参考版六个公开场景的前 60 步。要跑完整场景，去掉 `--max-ticks 60`。完整一轮可能持续数小时。

```sh
python -X utf8 -B tools/bench.py --mode http --max-ticks 60 --seed 2026122902
```

## 12 月 24 日更新

组委会的[九场景版本](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/tree/7151075cd61d047b7a528d47d562cb4dd841d527)新增 IE-02、IE-03 和 IE-S1。按[验证指南](docs/reproduce.md)在另一目录签出新版，通过 `tools/bench.py --official` 选择该目录。用 `tools/suite_report.py` 单独核对新版结果，保留原有对照。

按[线上 HTTP 约定](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/blob/7151075cd61d047b7a528d47d562cb4dd841d527/docs/participant-guide.md)，成功的 `/reset` 和 `/act` 只返回 `protocol` 和 `batch`。请检查代理或中间件是否额外添加了 `usage`、`debug` 等字段。即使响应的 HTTP 状态码为 200，多余的字段仍会导致联调失败。

## 公开范围

公开分支只维护自编源码、测试、脚本和说明。官方仓库、生成样本、虚拟环境、比赛日志、成绩文件、部署包和队内交接包均留在本地。请勿将账号、沙箱地址、密钥或未脱敏日志提交到 Git。上游代码按其来源和赛事授权使用。
