# 本地验证的复现步骤

## 九场景版本

先按根目录说明完成固定参考版的 CPU 包构建和 `tools/check_pack.py` 检查。下面使用同一压缩包和[12 月 24 日官方版本](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/tree/7151075cd61d047b7a528d47d562cb4dd841d527)独立验证。请在根目录 PowerShell 运行。首次签出新版时使用以下命令，已有该版本时跳过克隆步骤。

```powershell
$py = ".\.venv\Scripts\python.exe"
$latest = ".runtime/official-7151075"
git clone https://github.com/yijingbei/demo-of-Yijingbei-Competition-.git $latest
git -C $latest checkout --detach 7151075cd61d047b7a528d47d562cb4dd841d527
& $py -X utf8 -B "$latest/check_environment.py"
```

先做 9 场限步联调，再分两组跑完整对局。每次评测都使用新的输出目录，每步完成后先检查状态。完整对局耗时可能很长，默认串行执行。若已在同一机器完成过一轮，可使用独立数据目录并同步设置报告命令的 `--data` 和 `--output`。

```powershell
& $py -X utf8 -B tools/bench.py --official $latest --mode http --max-ticks 60 --seed 2026122902 --output .runtime/nine-smoke
& $py -X utf8 -B tools/bench.py --official $latest --mode http --scenario IE-02-DUAL-THREAT IE-03-SURFACE-RAID IE-S1-FEINT --seed 2026122401 2026122402 --output .runtime/nine-added/holdout
& $py -X utf8 -B tools/bench.py --official $latest --mode http --scenario IE-01-SINGLE-TARGET IE-05-MULTI-AXIS IE-13-DEEP-STRIKE IE-S2-LURE IE-S10-TWO-AXIS IE-15-BUOY-IDENTIFICATION --seed 2026122401 2026122402 --output .runtime/nine-returning/holdout
& $py -X utf8 -B tools/suite_report.py
```

只查看中间进度时，在最后一条命令末尾添加 `--partial`。完成后检查 `results/suite-9.md` 和 `results/suite-9.csv`。若遇到超时，按下文中断补测步骤操作，保留相同的 `--official $latest`，并让各组的 `holdout-retry-01` 与本组 `holdout` 同级。原始超时计零，禁止重复已完成的组合。

完整对局结束后可进入 Linux 在相同工作目录运行以下命令。每组使用一个服务进程，完成后重新运行 `tools/suite_report.py` 汇总。回放文件只用于本地验证。

```sh
python3 -E -S -B tools/http_replay.py --cpus 2 --data .runtime/nine-added --output results/nine-added-http.json
python3 -E -S -B tools/http_replay.py --cpus 2 --data .runtime/nine-returning --output results/nine-returning-http.json
```

## 六场景版本

在项目根目录进入已安装官方依赖的 Python 3.11 环境。先运行根目录说明中的单元测试并生成发布包。以下命令使用一个未占用的输出目录，不会替换已有整局结果。

```powershell
$py = ".\.venv\Scripts\python.exe"
$data = ".runtime/reproduce"
$out = "results/reproduce"
& $py -X utf8 -B tools/bench.py --mode coordinated adaptive --seed 2026122301 2026122302 --output "$data/reference"
& $py -X utf8 -B tools/bench.py --mode greedy naive --scenario IE-01-SINGLE-TARGET --seed 2026122301 2026122302 --output "$data/extra-ie01"
& $py -X utf8 -B tools/bench.py --mode http --seed 2026122902 --max-ticks 60 --output "$data/smoke-rc1"
& $py -X utf8 -B tools/bench.py --mode http --seed 2026122401 2026122402 --output "$data/holdout"
& $py -X utf8 -B tools/bench.py --mode coordinated --seed 2026122401 2026122402 --output "$data/control"
& $py -X utf8 -B tools/replay_check.py "$data/reference/adaptive" --output "$out/replay.jsonl"
& $py -X utf8 -B tools/check_pack.py --output "$out/pack-check.json"
& $py -X utf8 -B tools/report.py --data $data --output $out
```

每条命令结束后请检查退出码。为保持结果可比，报告检查每对基线的场景、随机种子、仿真版本和场景配置摘要，逐一核对部署测试的程序清单与源文件，并把短程联调从计分局中排除。发现缺场、错用版本、未补齐的超时或策略回退会中止正式汇总。

首轮验证对 6 个公开场景分别使用 2 个选版种子和 2 个新种子。两份参考策略在相同条件下比较，每个场景权重相等。发布包固定后才运行新种子，并用原来的默认策略作同条件对照。新种子不用于修改决策逻辑。官网成绩可能因随机场景、评测运行环境和轮次权重变化。

在 `matches.csv` 中，`adaptive` 和 `coordinated` 表示选版对照，`smoke` 表示限步联调，`holdout` 表示通过 HTTP 调用发布包的新种子首轮对局，`holdout-retry-*` 单列中断补测，`control` 是同一批新种子的默认策略对照。IE-01 的额外两种基线单独列在 `extra-ie01.csv`。其中也引用了选版时的四局，计算总场数时需去重。

## 遇到本地单拍超时

保留原始输出目录，查看 `summary.jsonl` 里状态为 `algorithm_failure` 的记录。只有本地裁判在 `participant.failure.json` 明确记录了传输阶段决策超时，才适用以下步骤。没有发生中断时跳过本节。

下面是本机首次中断的例子。请按自己的失败记录选择种子和场景。先用解压包和回环端口按序回放，确认超时当拍能否得到回复。诊断工具只发送参赛者可见请求，输出时间和摘要，不产生分数。若有 Ubuntu 环境，可用 `python3 -E -S -B` 运行同一命令，将结果另存为 `timeout-linux.jsonl`。

```powershell
& $py -E -S -B tools/timeout_probe.py "$data/holdout" --output "$out/timeout-windows.jsonl"
& $py -X utf8 -B tools/bench.py --mode http --scenario IE-S2-LURE IE-S10-TWO-AXIS --seed 2026122401 --output "$data/holdout-retry-01"
```

每次补测使用独立新目录，编号按两位递增。只补尚未成功结算的场景与种子组合。跨种子若中断场景不同，分别执行命令，避免生成多余组合。核验报告会拒绝替换已有完整结果或改动发布文件。首轮按原始零分计算中断损失，补测成绩另列。只查看运行进度时可给 `report.py` 添加 `--partial`。

## 复核服务与不同系统

`check_pack.py` 默认使用当前解释器。若有多个受信任的 Python，可在 `--python` 后依次填写可执行文件的绝对路径。工具会在临时目录解压并以 `-E -S -B` 启动，排除已安装依赖对自检的影响。参考环境使用 Windows 上的 3.11.14、3.12.11、3.13.3 和本机 Ubuntu 子系统的 3.12.3。

下列命令可选。在同一份工作区根目录运行，完成后再用前文的 `report.py` 命令更新汇总。Linux 端只需 Python 标准库和 Windows 侧生成的参考轨迹，无需再安装仿真引擎。已有的 Windows 汇总文件保留不动。

```sh
python3 -E -S -B tools/check_pack.py --output results/reproduce/pack-linux.json
python3 -E -S -B tools/replay_check.py .runtime/reproduce/reference/adaptive --output results/reproduce/linux-differences.jsonl --allow-roundoff
python3 -E -S -B tools/soak.py --rounds 50 --output results/reproduce/soak-linux.json
```

完整新种子对局全部结算后，还可在 Linux 运行以下独立验证。使用同一份 CPU 压缩包启动一个服务进程，对所有已结算组合依次回放。工具会先复核提交文件与原始日志，仅把每拍选手可见的请求发给本机服务。对局之间发送关局和探活请求，出现非浮点差异或服务警告将中止。文件保存在本地，完成后重新运行 `report.py` 更新汇总。

```sh
python3 -E -S -B tools/http_replay.py --cpus 2 --data .runtime/reproduce --output results/reproduce/http-replay.json
```

`--cpus 2` 只限制本次进程及其子进程可用的逻辑 CPU，并不模拟 Delta 的内存限制或公网线路。其他系统可省略该选项。若使用 Windows 子系统，先切换到与原评测完全相同的工作目录。

`--allow-roundoff` 仅接受动作载荷中角度、速度和高度的浮点数值偏差，绝对差必须小于或等于 1e-9。严格匹配计数保持原值。任何对象、顺序、类型、整数或其他字段变化都将判为不同。固定输入回放不会重新推进仿真。

在 Windows 上复测持续服务，可在空闲时运行下列命令。该程序从解压包单独启动一个进程，交替处理两份带不同会话编号的样例，全部请求通过本机回环地址。每轮都会检查存活状态。测试客户端使用 10 秒连接和读写超时，任何超时都会导致检查失败。

```powershell
& $py -E -S -B tools/soak.py --rounds 50 --output "$out/soak-windows.json"
```

若本机连续短连接曾在 `phase=connect` 阶段失败，先保留失败日志，再单独验证以下模式。每次建连限 200 毫秒，最多尝试 3 次。建立连接后只发送一次，回复超时不会自动重发。统计中的 `connect_retries` 表示连接重试，`retries` 表示刻意发送的相同决策请求，两者分开统计。

```powershell
& $py -E -S -B tools/soak.py --rounds 50 --retry-connect --output "$out/soak-recovery.json"
```

## 交接归档

本项目默认读取 `.runtime` 和 `results`。要按以上新目录复现，请保留命令中的 `--data` 和 `--output`。在本地报告完成后，`tools/team_kit.py` 将默认的 `results`、CPU 包、操作指南及项目文件打入队内开发包。它不读取个人配置，也不会包含外部仓库与原始仿真轨迹。若只需部署，使用 `release/yijingbei-cpu.zip`。

根目录的核验工具读取本地生成的评测日志，只有 `cpu_agent` 服务会部署到沙箱。不要把整套工作区或云端账号文件交给比赛服务。
