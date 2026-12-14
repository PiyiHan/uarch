# uarch

`uarch` 管理面向策略探索和 RTL 优化的分层节点。设计师通过主 Agent 审阅目标和候选。CLI 管理 contract、父子快照、worker 调用和 RTL 拓扑。项目自己的脚本负责仿真、测量和综合。

- [当前实施和命令](POC_PLAN.md)
- [原始设计方案](Agent_辅助分层微架构_RTL_设计与_PPA_优化框架方案.md)
- [仲裁器功能规格](specs/rr_arbiter.md)

## 主控推荐入口：一份运行配置，三类动作

Spec 描述设计，Contract 规定场景、目标和验收标准，CLI 帮助列出工具能力。[uarch.project.json](uarch.project.json) 只把现有项目接到这些能力：`contract` 指向目标，`source` 指向待复制的设计目录，`level` 是起始层级，`editable` 是允许给 worker 的文件，`check` 是项目自己的验收命令。文件名相对入口文件，`editable` 相对 `source`。此示例是 L2 仲裁器回归，不能代表 L1 算法探索或所有 contract 场景都已覆盖。

```sh
./uarch.py project show
./uarch.py project init
./uarch.py project check baseline
# 仅对已获授权的模型与可外发输入执行。task.md 由主控准备，包含目标、约束、交付说明。
./uarch.py job start narrow --parent baseline --level L3 --task task.md --model opencode/deepseek-v4.1-flash-free
./uarch.py job status narrow
# returned 后收集，审阅差异；审核通过才冻结。
./uarch.py job collect narrow
./uarch.py tree freeze narrow
./uarch.py project check narrow
./uarch.py project report --node narrow
```

- 默认存储 `.uarch/tree`，可用全局参数 `--store PATH` 区分批次，HTML 在其父目录。`project --file PATH ...` 和 `job start --file PATH ...` 允许指定其他入口。低层 `tree`、`contract`、`agent run` 等命令仍可独立使用。
- 每个 `job start` 使用新候选 ID、新进程和仓库外临时目录。只复制 `editable`，不自动复制 contract、测试集、许可证环境或父目录。配置了 `worker_checks` 的层级允许 Worker 自检、修复与重试，主控负责独立复验。只使用受信任的项目配置和经审核的任务。`agent run` 是旧的直接模式，没有这些限制。
- `starting → running → returned → collected` 表示进程与交付状态，和 `project check` 是否通过、设计师是否晋升分开。`job cancel ID` 请求中止本地独立进程组、拒绝后续收集；不保证远端计费立刻停止。`unknown` 时应核实原会话，不要立即重派。事件与交付摘要保存在节点目录；系统临时目录在收集前不能清理，收集后仍需按站点策略清理。
- `uarch_agent.py` 中 `BACKENDS` 注册后端。OpenCode 使用 `--standalone`、筛选继承环境和工具权限，收集时按文件清单及摘要检查，拒绝越界、符号链接、冲突或未申报的修改。它不是 OS 安全边界，全局配置与缓存可能仍可见。敏感内容应在独立账号、容器或受控主机处理，不能仅靠此功能送往外部模型。
- 对每个冻结节点，主控执行受信任的 argv，将 `{work}` 替换为本次快照副本，`{out}` 替换为新的输出目录。命令在入口目录运行，验收失败必须以非零码退出，成功时写 `{out}/result.json` 非空 JSON 对象。HTML 自动读取节点 `check.json` 和 `handoff.json`。结果摘要、contract 或命令不符时不显示旧结果。工程脚本、库和工具版本如影响可比性，应由项目命令记录到结果里。

## 同层自检与独立验收

Manifest 由主控读取。`worker_checks` 按层级提供可信命令数组，Worker 只看到任务、层级、可改文件、当前环境标识和固定的 `./uarch-check`，不会收到整份 Manifest。启用该能力的示例是 L2/L3 的三组仿真回归，省略综合。没有配置对应层级时不开放 Shell。需要允许 Worker 了解的功能、测试点和设计意图由主控明确写入任务。

- 对同一父快照和目标层级，首个任务绑定检查命令、项目根、Contract 摘要及当前层的环境引用。切换检查口径需另起基线。每次自检创建独立目录，把 `editable` 叠加到父节点输入上；`{work}`、`{out}`、`{env}` 分别指向输入副本、输出目录、校验过摘要的环境资产清单。Worker 检查脚本应读取该清单（若有），成功返回 0，失败返回非零并打印可公开的简短诊断。当前命令和环境引用被固定，外部脚本、依赖和工具版本不会自动冻结。
- OpenCode V2 使用项目级 `opencode.json` 规则，默认拒绝、显式允许读写任务文件和精确的 `./uarch-check` 调用。Worker 自检有 120 秒单次限制，返回日志尾部；检查脚本会执行待测代码，工具权限不是系统沙箱。不要把秘密写入日志或将留出用例作为自检脚本。每次尝试的证据保存在节点的 `preflight-*/evidence.json`。若最后一次失败或提交文件发生变化，`job collect` 会拒绝导入。`project check` 仍在冻结后独立运行。
- 异步入口 `job start` 派生候选并启动后台 Python runner，随后返回。runner 等待 OpenCode 并写入 job 状态，不会自动唤醒主 Agent。旧的 `agent run` 仍会阻塞，也不应用这些任务权限。
- `topology extract` 使用 Slang 保留层次，报告可按实例展开局部图和连接表。按各自模块作用域解释 bit ID；已扁平化或未提供内部实现的模块不能还原内部层次。

## 内网复用已有流程

```sh
export UARCH_EDA_CONFIG=/absolute/path/to/site.json
./uarch.py eda flow dc --source path/to/rtl --work .uarch/dc-01 --script /absolute/path/to/existing.tcl --dry-run
./uarch.py eda flow vcs --source path/to/rtl --work .uarch/vcs-01 --dry-run
```

去掉 `--dry-run` 才真正执行。DC 直接调用 `dc_shell -f`；其它站点脚本可用 `flows` 指定 argv，示例见 [eda.example.json](eda.example.json)。两者都在新的工作目录运行，接收 `UARCH_SOURCE` 和 `UARCH_OUTPUT` 绝对路径。`executed` 仅代表命令正常退出。需要同一份脚本参与 `project check` 时，直接用项目命令调用现有流程并输出 `result.json`，不需要由框架生成工艺 Tcl。

## 查看 HTML 报告

本地示例生成在 `.uarch/report.html`。可以从 VS Code 文件树打开，用 HTML 预览扩展查看，或者在浏览器打开。报告包括 contract、搜索树、当前节点的顶层拓扑、对象注释和可选的 benchmark 结果。报告是单个 HTML 文件。系统有 Graphviz `dot` 时，生成器嵌入 SVG。表格和注释可独立查看。

有节点记录后，在流程末尾调用一行。`--store` 默认为 `.uarch/tree`，`--output` 默认为 `.uarch/report.html`。

```sh
python3 render_report.py --node candidate
```

本地示例树使用 `.uarch/demo-tree`。在新的工作区，可用以下命令创建一个带注释的最小示例并生成报告。

```sh
./uarch.py --store .uarch/demo-tree tree init scan --level L2 --source benchmarks/rr_arbiter/rtl --contract contracts/rr_arbiter.proposal.json
./uarch.py --store .uarch/demo-tree tree freeze scan
./uarch.py --store .uarch/demo-tree tree fork candidate --parent scan --level L3
./uarch.py --store .uarch/demo-tree topology extract candidate --top rr_arbiter rr_arbiter.sv
./uarch.py --store .uarch/demo-tree topology annotate candidate net:rr_arbiter/start_q '下一次搜索的起点'
python3 render_report.py --store .uarch/demo-tree --node candidate
```

跑完 benchmark 后，可以在渲染命令中加上 `--benchmark .uarch/rr_arbiter/result.json`。

## 重跑仲裁器

需要 Python、Verilator 和 Yosys。仿真、综合日志和 `result.json` 默认写到 `.uarch/rr_arbiter/`，可用 `--output` 指定其它目录。

```sh
python3 -m benchmarks.rr_arbiter.scenario contracts/rr_arbiter.proposal.json
python3 -m benchmarks.rr_arbiter.run --seed 42
```

第一个命令执行 contract 草稿中的公平性测量。第二个命令分别对扫描式和分段优先式 RTL 做逐拍回归，并验证关闭停顿锁定后会出现预期分歧。综合代理指标按 `N=8, DATA_W=32` 同配置生成。

## 测试 OpenCode 连接

```sh
./uarch.py agent run --node candidate --task /path/to/task.md --model opencode/deepseek-v4.1-flash-free
```

2026 年 12 月 13 日已通过这个免费模型的真实会话测试。CLI 收到会话 ID，模型返回 `UARCH_SMOKE_OK`。模型的可用性以本机 `opencode models` 为准。可加 `--timeout 160 --event-log /path/to/new-events.jsonl`，让 CLI 在运行中保存事件并在超时后返回已有会话信息。拓扑提取另需支持 `read_slang` 的 Yosys。

## 测试资产与软件优先演练

```sh
./uarch.py cases inspect contracts/rr_arbiter.tests.json --root .
python3 -m benchmarks.rr_arbiter.software_first
```

`test_points` 记录设计师的 `id`、`requirement`；`test_cases` 记录 `id`、`kind`、`path` 和关联的 `points`。两者均可省略或留空。既有资产由设计师或主 Agent 登记，路径按 `--root` 解析；没有用例时先写测试点，主 Agent 可用普通 `agent run` 任务生成用例并登记。`unlinked_points` 指未关联到现存资产的要求，文件存在不代表覆盖。节点复制 contract，但外部路径仍按原项目根目录解析。

演练在独立 `.uarch/software-first-*` 目录创建 L0、两个 L1 和一个 L2。固定优先级是轮转规格的反例。只有通过手写预期的轮转分支进入 RTL，复用已有实现。案例使用 N=3、DATA_W=8。输出的 `report.html` 展示测试点和树；`tree/rtl/work/imported.jsonl` 可反复软件回放。

```sh
./uarch.py cases monitor benchmarks/rr_arbiter/cases/ports.json --output monitor.svh
# 将 monitor.svh 包含到有权访问端口的仿真 scope，运行原有 testbench 后：
./uarch.py cases import benchmarks/rr_arbiter/cases/ports.json uarch.csv --output imported.jsonl
python3 -m benchmarks.rr_arbiter.replay imported.jsonl --ports 3 --width 8
```

端口映射与 DUT 解耦。单时钟上升沿 active 区采样，输入需提前稳定，观察的是 NBA 更新前的值；同沿 blocking 驱动需要在项目端适配。CSV 按映射顺序以十六进制存储，遇到 X/Z 报错。JSONL 中 `observed` 是原运行观测，`expected` 才是指定预期。加密 SV 需在有授权的仿真器中运行并可观察接口，不直接解析密文。逐拍输入回放限相同握手语义；跨策略改变 ready 或响应时序时，应由独立事务源重驱，不能机械复用原始逐拍输入。

## 分场景性能与候选预估

```sh
python3 -m benchmarks.rr_arbiter.performance
python3 -m unittest discover -s tests
```

从项目根运行，需 Icarus Verilog、vvp 和带 Slang 插件的 Yosys。输出目录 `.uarch/performance-*/` 下的 `report.html` 汇总各场景和预估，`result.json` 保留原始矩阵、延迟以及快照和环境摘要。[实验口径](specs/arbiter_performance.md) · [Contract](contracts/arbiter.performance.json)。本实验没有执行综合，不自动晋升候选。

## 给 Agent 的入口

主 Agent 可以读取 [.agents/skills/uarch/SKILL.md](.agents/skills/uarch/SKILL.md)，或把该短文作为项目说明。只需给出项目根目录、contract、现有节点（如有）、设计意图和项目验证命令。子会话不需要安装 Skill。`agent run --node ID --task TASK --submit` 把节点上下文和交付格式放进任务，配合 `--event-log NEW_FILE` 可以避免把所有事件带回主 Agent。`submission.json` 有 `summary`、`assumptions` 和相对文件路径数组 `artifacts`。`agent collect --node ID` 仅校验已有交付和计算摘要，不运行模型，不接受 worker 自报分数作为验收。若调用端超时，在原会话工作目录运行 `./uarch.py agent status SESSION_ID --cwd WORKSPACE`。`idle/succeeded` 是后端会话状态，不是功能验收；状态不明时不要盲目重派。独立工作区不等于 OS 沙箱；不要把不允许外发的文件交给云端模型。

## 明文翻译与黑盒环境测试

1. `python3 -m benchmarks.env_probe.check` 在 `.uarch` 下创建新目录，打印其路径。用 Icarus 仿真明文 SV，再用 Verilator `--protect-lib` 构建 DPI 库、包装模块和独立仿真程序；先逐拍对比两条采集路径。它不是 IEEE 1735 解密或验证。需要授权的商业仿真器、真实加密样本和可见边界才能验收后者。
2. 用上一步路径设置 `RUN`。下列循环会真正调用两个 OpenCode 会话。实验只使用本地生成的小型样本。`translate` 获得源码，`infer` 的工作目录只有训练采样。工作目录分离是输入约定，不是强隔离。

```sh
for task in translate infer; do
  ./uarch.py agent run --cwd "$RUN/$task" --task "$RUN/$task.md" --submit --model opencode/deepseek-v4.1-flash-free --timeout 150 --event-log "$RUN/$task.jsonl"
done
```

3. 审阅两个 `model.py` 后运行 `python3 -m benchmarks.env_probe.check --check "$RUN"`。检查器将执行提交的代码。不能信任的提交需额外沙箱。`scores.json` 同时记录逐位失配和 valid/有效负载失配。任何逐位失配返回 1，不能用协议级匹配掩盖原始偏差。留出数据含中途复位和随机反压；再次给 worker 提供反例后需另换留出集。

## EDA 接口

单一调用边界在 `uarch_eda.py`。默认为 Verilator 批量仿真、Icarus 交互仿真、Yosys 综合和 Slang 拓扑分析。`benchmarks.env_probe` 专门用固定的开源工具对照两条采样路径。`./uarch.py eda doctor` 只检查命令位置，不验证许可证。把 `eda.example.json` 复制到本地受信任的配置目录，设置 `UARCH_EDA_CONFIG` 指向其绝对路径；`tools` 字段可以替换为站点包装脚本路径。运行仍需在配置了许可证和运行环境的主机上进行。

```sh
./uarch.py eda simulate --backend vcs --top tb --work .uarch/vcs-test --dry-run /path/to/IP.vp /path/to/tb.sv
```

去掉 `--dry-run` 后使用新工作目录，先编译再运行，保存 `build.log`、`sim.log`，`executed` 仅代表进程正常退出。用项目自己的 checker 验收功能。直接列出的源文件若含 VCS `protected128` 或 `pragma protect begin_protected` 标记，当前策略只允许显式选择 VCS，保留原始文件；标记检查不是密码学鉴定，也不解析 `include`、嵌套 filelist 或宏。只对明文 wrapper 生成拓扑。受保护 IP、仿真日志及内部路径不要发送给外部模型。

- `simulation` 选择 `vcs`，`flags.vcs` 为额外编译参数数组；编译目录不同于项目目录，建议绝对路径。`interactive` 独立配置，要求 wrapper 支持逐拍 stdin/stdout，不要把工具 banner 当作采样。
- `uvs` 为站点适配器协议，不能直接假设原生 UVS 参数与 VCS 一致。`tools.uvs` 接收最后一个参数 JSON，含 `top, files, parameters, defines, include_dirs`，在当前目录生成可运行的 `./simv`；不默认支持 VCS 专有加密格式。
- `synthesis=dc` 调用 `dc_shell -f <dc_script>`。项目 Tcl 在输出目录运行，读取 `UARCH_TOP`、`UARCH_PARAMS`（JSON）、`UARCH_VARIANT`，向 `UARCH_METRICS` 指定的新文件写非空 JSON 对象。工艺库、约束、单位和错误检查由站点脚本负责，不能直接把 DC 指标放入 Yosys 代理指标比较图。商业后端尚待内网实测。

## 推断点与复验

`submission.json` 可选 `inferences` 数组，单项如 `{"id":"reset.data","claim":"复位同拍 data 清零","evidence":"仅观察到初始复位","probe":"在 data 非零时复位"}`。保持 ID 稳定，便于跨模型修订比较。`agent collect` 校验字段及 ID 唯一性。`benchmarks.env_probe.check --check` 把提交说明、模型摘要、语料摘要及每个差异的观察值/预测值记录到 `evidence/<内容摘要>.json`，旧版无推断点的交付仍可复验。推断由 Agent 提出，工具给出反例；不自动将猜测标成已证明。
