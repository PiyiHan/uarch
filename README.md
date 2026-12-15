# uarch

设计师通过主 Agent 控制探索。框架管理节点、证据、派发和报告；设计可以从不完整的原始资料开始，也可以使用已配置模板。

[架构与职责](docs/architecture.md) · [验证与回归](docs/validation.md) · [六个独立设计](benchmarks/README.md) · [离线工具](docs/yosys-offline.md)

## 选择入口

`engine/` 是通用引擎，`uarch` 是命令入口；`tests/` 是仓库回归。`benchmarks/` 只保存可复用输入，运行副本放在 Git 忽略的 `workspaces/` 或仓库外。不要在源设计里直接跑项目命令。

### 原始输入：六个独立 Benchmark

`axi_crossbar`、`axis_ram_switch`、`pulp_id_queue`、`pulp_omega_net`、`bsg_wormhole_router` 和 `opentitan_hmac` 不携带框架清单。可只给设计者所需的部分：

```sh
./uarch project create benchmarks/pulp_id_queue workspaces/queue-task --include spec.md
./uarch -C workspaces/queue-task project show
# 仅 RTL 用 --include rtl；组合输入可重复 --include。默认复制完整设计。
# 控制器独立评测，candidate-rtl 只含待测设计源文件：
python3 -B benchmarks/pulp_id_queue/verify.py --rtl-dir /path/to/candidate-rtl --output "$(mktemp -d)/check"
```

没有默认清单时 `show` 返回 `unconfigured` 和已有条目，不自动执行 `verify.py`。主控与设计师确认目标，补齐可执行输入，写入 Contract 和 Manifest 后再 `init`。若需要隐藏 TB，不能默认复制全目录；由控制端单独持有评测器。切片用于本地实验，分发时保留上游许可证和声明。

### 已配置模板：分层仲裁器示例

以下 `ua` 示例只适用于 [rr_arbiter](benchmarks/rr_arbiter/uarch.project.json)。`env_probe` 是单独的采样夹具。

```sh
W=workspaces/my-arbiter
./uarch project create benchmarks/rr_arbiter "$W"
ua() { ./uarch -C "$W" "$@"; }
ua project show
# 在 Workspace 内确认 specs/、contracts/、tests/、policy/ 和入口配置后再冻结。
ua project init
ua project check baseline
ua project report --node baseline
```

输出 `reports/index.html`（VS Code 可预览），运行数据在 `.uarch/tree/<节点>/`。`work/` 为节点编辑区，`snapshot/files/` 为冻结版本。模板中的 `rtl/` 是旧参考实现，不是 Worker 交付。`-C` 下的任务、命令及清单路径相对于 Workspace。自定义 `--store PATH` 必须全程一致，报告写入其父目录 `report.html`。旧根目录实验已清理。

## 已有 RTL 或用例不全

`project show` 依据 Manifest 的 `level` 给出 `entry`，同时列出 `source` 内的 RTL 和 Contract 登记的用例、存在性、未关联测试点。这不是根据文件名猜顶层。已有 RTL 时把入口设为 L2/L3，冻结当前代码，先测原实现，再同层优化。模板已有 `uarch.regression.json`，命令见下方。需要回到架构层时，优先从已有 L1 祖先开新分支；没有祖先则在另一份清单/树里建立推断模型，记录原快照摘要和假设并对拍，不倒置父子关系。这是证据来源而非派生关系：例如 B 树的 L1 模型推断自 A 树的 L2 快照，不能反过来把它当作 A 的历史父节点。当前可在意图/推断点里记录来源和反例，报告只画真实父子边，不自动生成跨树连线。

有 SV 时复用 TB；反馈相关测试应恢复事务驱动逻辑，不能固定输入波形。加密 TB 只使用授权仿真接口。没有用例时先登记 `test_points`，生成并审阅后再登记案例；空用例清单不等于功能通过。`project init` 仍需入口、源码目录、Contract 和项目验收脚本。

## 快速反馈、交付与签核

[离线安装说明](docs/yosys-offline.md)。一次性检查：

```sh
./uarch eda fast --top rr_arbiter --work "$(mktemp -d)/check" benchmarks/rr_arbiter/rtl/rr_arbiter.sv
```

项目 Manifest 选择需要快速反馈的层：`"fast_rtl":{"L2":{"top":"router","sources":["router.sv"],"params":{"N":4,"D":4}}}`。源文件是快照内的显式相对路径，参数为整数。可选 `maxima` 在该层限制 `flops`、`generic_cells` 或 `path_depth`，超出时自检直接返回测量值和限制，必须修正才可收集；只对同版本、参数和映射口径使用，不替代商业约束。Yosys `read_verilog -sv` → 扁平化通用综合和 `check -assert` → Verilator lint → 项目功能脚本。先用工具诊断阻止不合法实现；拒绝直接列出的加密文件，不递归解析 include。复杂宏、库和厂商语法请使用可信项目流程。配置过该层就必须有 Worker 自检；结果自动随 `job collect` 返回，`project check` 从冻结副本重跑，不能用 Worker 自述替代。`fast_rtl` 不调用 DC；项目验收脚本是否另跑 DC 由项目控制。逻辑深度不是时序，单元数不是物理面积。旧树不要覆盖绑定，更新模板后创建新基线。

`ua project export NODE [--out NEW_DIR]` 仅导出独立验收通过且证据匹配的冻结候选。默认 `exports/NODE/` 含整个 `source/`、Contract、节点及祖先决策、验证结果和单节点报告，不是晋升或签核。内部路径、源码、推断、报告可能敏感，仅供本地审阅。

## L1 并行探索：一个候选、两个场景

以下示例沿用 `ua`，会调用外部模型，只派发授权任务。每个 ID 只启动一次。Worker 只看到授权文件、任务及指定的自检入口。控制器验收额外跑留出流量，不采信 Worker 自报评分。

```sh
for n in rotate age weighted; do
  ua job start "$n" --task "tasks/$n.md" --model opencode/deepseek-v4.1-flash-free
done
ua job status age
# returned 后收集，审阅，再冻结。
ua job collect age
ua tree freeze age
ua project check age
ua project report --node age
```

`job cancel ID` 请求中止；状态不明先核对会话。工作目录及工具权限不是 OS 沙箱，不外发受限数据。`editable` 可按层级配置：本例 L1 仅 `policy.py`，L2 仅 `router.sv`。父策略随快照继承，主控在硬化任务中给出经审核的参考行为和接口。L2 独立检查用同一软件策略和固定测试环境逐拍对拍。新版模板的 L2 自检和主控验收都执行快速综合和 lint，商业签核独立运行。

## 节点决定与分层指标

每个节点独立维护 `designer_decisions` 和 `agent_recommendations`，通过 `tree inspect ID` 或 HTML 查看。Contract 写通用约束；某个候选为什么继续或停止，写在节点上。只记录来源和理由，不是身份认证。例：

```sh
ua tree decide age promote --by agent --reason '建议进一步综合验证'
# 仅在设计师明确授权后，由主控引用实际原话或记录 ID：
ua tree decide age promote --by designer --reason "$REASON" --source "$CONFIRMATION"
```

- 设计师最近一次 `hold` / `prune` 禁止从该节点继续派生，不影响兄弟节点或已启动的任务；`continue` 重新允许同层探索。项目节点跨一层必须有 `promote`（可撤回的探索授权，不是定版）和匹配的独立验收证据，子节点存 `parent_approval`。Agent 建议不能解锁。裸 `tree init` 仅用于非托管的手工实验，不等于项目审批。历史决策不是当前结果的通行证。
- 草稿没有指标时可省略 `metrics`，目标保留 `intent`、不填 `metric_id`。正式比较前明确测量定义、场景、方向、单位。`levels` 可限制适用层级（如 `["L1","L2"]`），口径改变请另起指标 ID 和修订版，不能改写旧节点。
- 项目验收输出 `workloads[用例名][场景 ID][指标 ID] = 数值`。对于主动声明适用层级的指标或已返回 `workloads` 的项目，每个返回的用例必须具备本层全部指标。`project check` 在 `measurements` 中仅返回这些指标，不采用 Worker 评分；矩阵等详情仍留在原始 JSON。不使用该协议的旧项目保留原始验收输出。验收脚本负责检查是否漏跑了用例。
- `tree assess ID --file FILE` 记录高层预估：非空文本 `area`、`timing`、`assumptions`、`recommendation` 和可选 `power`。估计、实测和决策互相独立。

`continue` 可取消继续跨层的授权并允许同层派生。新决定只影响未来派生，保留历史子节点及其授权依据。旧记录的 `trial` 按原证据兼容，新决策只用 `promote` 表示允许进入下一层。

### 什么必须通过，什么只是偏好

- **门禁**：`metrics[]` 中可选 `"gate":{"min":0,"max":40}`，可仅填一侧，含边界。按该指标的 `levels`、`scenario_id` 对每个返回的 workload 校验，缺失、非有限值或越界均失败。当前层有门禁时，已配置的 Worker 自检和独立验收都要写 `{out}/result.json` 的 `workloads`，用同一套规则。门禁会下发给该层 Worker，不要写入私密信息。协议等非数值 `constraints` 仍由项目 checker 实现。
- **偏好**：`objectives[]` 的 `intent`、`preference`、`priority`、`weight` 等描述取舍，不作为通过条件。例如“优先全局公平”不自动变成“极差必须为零”。
- **评分**：可选顶层 `scoring` 字符串记录公式、归一化、聚合口径或项目评分脚本引用。只对达标候选用独立测量排序。框架不执行公式、不自动加权、不采用 Worker 自报总分。需要复现评分时把脚本登记在 `verification_files`。

`implementation.L2` 只放可发给 Worker 的行为要求和实现自由度；主控不自动传整份模型。`{contract}` 指向冻结副本，项目检查器定义具体比较方式。仲裁器默认 `comparison: cycle` 比端口行为而非寄存器；若明确允许改变调度，可在新修订中使用 `{"comparison":"outcome","maxima":{"write.destination_gap":1,"read.max_fifo_wait":40}}`（仅格式示例）。`outcome` 不依赖 Python 策略，仍检查握手、停顿、复位、逐源 FIFO 数据与排空，按 RTL 重新驱动、测量。此处 `maxima` 是该基准允许偏离逐拍行为的边界，不能取消通用指标门禁，也不代表逐拍等价或支持任意流水线。不能在失败后自行改成宽松模式。

## 预算与验证依赖

Manifest 可声明 `"budget":{"max_checks":10,"timeout_seconds":900}`。未设的项不限。每次实际自检（包括失败）计一次，余量反馈给 Worker；超额不再执行，但仍可提交最后通过的同一份文件。`job status` 显示 `checks_used` 和预算。整个本地模型进程超时为 `timed_out`，不收集；不保证远端同步停止。主控独立验收不占用该预算。

`verification_files` 列出相对项目根的验证脚本、测试平台等文件。`project init` 记录内容摘要；派发、自检、收集、验收、报告和晋升时核对。例：只改 FIFO 等待时间计算脚本，尽管策略与流量完全没变，指标也可能变。检测到改动时恢复原文件或创建新基线。这里检测变化而非备份文件；未登记的依赖、工具版本和工艺库仍需工程侧管理。

## 同层自检与独立验收

Manifest 由主控读取。`worker_checks` 按层级提供可信命令数组，Worker 只看到任务、层级、可改文件、当前环境标识和固定的 `./uarch-check`，不会收到整份 Manifest。`uarch.regression.json` 的 Worker 使用快速综合、lint 和三组仿真，不运行商业综合。没有配置对应层级时不开放 Shell。需要允许 Worker 了解的功能、测试点和设计意图由主控明确写入任务。

- 对同一父快照和目标层级，首个任务绑定检查命令、项目根、Contract 摘要及当前层的环境引用。切换检查口径需另起基线。每次自检创建独立目录，把 `editable` 叠加到父节点输入上；`{work}`、`{out}`、`{env}` 分别指向输入副本、输出目录、校验过摘要的环境资产清单。Worker 检查脚本应读取该清单（若有），成功返回 0，失败返回非零并打印可公开的简短诊断。验证脚本需显式登记。
- OpenCode V2 使用项目级 `opencode.json` 规则，默认拒绝、显式允许读写任务文件和精确的 `./uarch-check` 调用。自检中的功能脚本和 Yosys 各限 120 秒，lint 限 60 秒，返回日志尾部；检查脚本会执行待测代码，工具权限不是系统沙箱。不要把秘密写入日志或将留出用例作为自检脚本。每次尝试的证据保存在节点的 `preflight-*/evidence.json`。若最后一次失败或提交文件发生变化，`job collect` 会拒绝导入。`project check` 仍在冻结后独立运行。
- 异步入口 `job start` 派生候选并启动后台 Python runner，随后返回。runner 等待 OpenCode 并写入 job 状态，不会自动唤醒主 Agent。旧的 `agent run` 仍会阻塞，也不应用这些任务权限。
- `topology extract` 使用 Slang 保留层次，报告可按实例展开局部图和连接表。按各自模块作用域解释 bit ID；已扁平化或未提供内部实现的模块不能还原内部层次。

## 内网复用已有流程

```sh
export UARCH_EDA_CONFIG=/absolute/path/to/site.json
./uarch eda doctor
./uarch eda flow spyglass --source path/to/rtl --work .uarch/lint-01 --dry-run
./uarch eda flow uvs --source path/to/rtl --work .uarch/uvs-01 --dry-run
./uarch eda flow dc --source path/to/rtl --work .uarch/dc-01 --script /absolute/path/to/existing.tcl --dry-run
./uarch eda flow vcs --source path/to/rtl --work .uarch/vcs-01 --dry-run
```

去掉 `--dry-run` 才真正执行。DC 直接调用 `dc_shell -f`；其它站点脚本可用 `flows` 指定 argv，示例见 [eda.example.json](engine/eda.example.json)。命令在新工作目录运行，接收 `UARCH_SOURCE` 和 `UARCH_OUTPUT` 绝对路径（分别对应 `{work}` 和 `{out}`）。SpyGlass 的规则集、waiver、严重级别阈值由站点 wrapper 负责；违规时必须返回非零。UVS 整套工程脚本使用 `flows.uvs`，与下文单独编译仿真的 `tools.uvs` 不同。`executed` 仅代表命令正常退出。需要同一份脚本参与 `project check` 时，直接用项目命令调用现有流程并输出 `result.json`，不需要由框架生成工艺 Tcl。

## 验证与回归

```sh
PYTHONPATH=engine python3 -B -m unittest discover -s tests -v
ua cases inspect contracts/rr_arbiter.tests.json --root .
# 已有 RTL 的独立回归用另一份树，避免与策略试验混用。
ua --store .uarch/regression/tree project --file uarch.regression.json init
ua --store .uarch/regression/tree project --file uarch.regression.json check baseline
```

回归不需要历史实验或云模型。硬件部分需要 Icarus、Verilator 和带 Slang 的 Yosys。Graphviz 可生成嵌入报告的 SVG。详见[实验口径](benchmarks/rr_arbiter/specs/arbiter_performance.md)、[集成测试和已知边界](docs/validation.md)。

```sh
ua cases monitor tests/cases/ports.json --output monitor.svh
# 在接口可见的授权仿真作用域包含 monitor.svh，运行后转换：
ua cases import tests/cases/ports.json uarch.csv --output imported.jsonl
(cd "$W" && python3 -m tests.replay imported.jsonl --ports 3 --width 8)
```

单时钟上升沿采样；CSV 遇 X/Z 报错。`observed` 是实测而非规格。握手时序变化时应由事务源重新驱动，不能机械重放旧输入。

## 给 Agent 的入口

主控只需[短 Skill](.agents/skills/uarch/SKILL.md)、入口路径、设计意图和现有节点。Worker 不需要 Skill，任务中会自动提供文件范围、检查入口和交付格式。`submission.json` 包含 `summary`、`assumptions` 和相对路径数组 `artifacts`。`agent run/collect` 只保留 `--cwd` 独立任务模式，节点统一改用 `job start/collect`。`agent status` 可核实历史会话。

## 明文翻译与黑盒环境测试

1. `PYTHONPATH=engine python3 -m benchmarks.env_probe.check` 在 `.uarch` 下创建新目录，打印其路径。用 Icarus 仿真明文 SV，再用 Verilator `--protect-lib` 构建 DPI 库、包装模块和独立仿真程序；先逐拍对比两条采集路径。它不是 IEEE 1735 解密或验证。需要授权的商业仿真器、真实加密样本和可见边界才能验收后者。
2. 用上一步路径设置 `RUN`。下列循环会真正调用两个 OpenCode 会话。实验只使用本地生成的小型样本。`translate` 获得源码，`infer` 的工作目录只有训练采样。工作目录分离是输入约定，不是强隔离。

```sh
for task in translate infer; do
  ./uarch agent run --cwd "$RUN/$task" --task "$RUN/$task.md" --submit --model opencode/deepseek-v4.1-flash-free --timeout 150 --event-log "$RUN/$task.jsonl"
done
```

3. 审阅两个 `model.py` 后运行 `PYTHONPATH=engine python3 -m benchmarks.env_probe.check --check "$RUN"`。检查器将执行提交的代码。不能信任的提交需额外沙箱。`scores.json` 同时记录逐位失配和 valid/有效负载失配。任何逐位失配返回 1，不能用协议级匹配掩盖原始偏差。留出数据含中途复位和随机反压；再次给 worker 提供反例后需另换留出集。

## EDA 接口

引擎调用边界在 `engine/uarch_eda.py`。独立 Benchmark 的 `verify.py` 自行调用 Verilator 和 Yosys Slang，不受这里的后端配置影响。默认为 Verilator 批量仿真、Icarus 交互仿真、Yosys 综合和 Slang 拓扑分析。`benchmarks.env_probe` 专门用固定的开源工具对照两条采样路径。`./uarch eda doctor` 列出默认后端、缺失依赖 `missing_for_backends`、`fast_rtl`、Slang 加载结果和独立的 `flows` 状态。它试加载 Yosys Slang 插件；商业流程只检查 argv 首个可执行文件及 DC Tcl 可读性，不运行商业工具，不检查脚本内部依赖或许可证。未选用的商业流程缺失不阻止开源检查。把 `eda.example.json` 复制到本地受信任的配置目录，设置 `UARCH_EDA_CONFIG` 指向其绝对路径；`tools` 字段可以替换为站点包装脚本路径。运行仍需在配置了许可证和运行环境的主机上进行。

```sh
./uarch eda simulate --backend vcs --top tb --work .uarch/vcs-test --dry-run /path/to/IP.vp /path/to/tb.sv
```

去掉 `--dry-run` 后使用新工作目录，先编译再运行，保存 `build.log`、`sim.log`，`executed` 仅代表进程正常退出。用项目自己的 checker 验收功能。直接列出的源文件若含 VCS `protected128` 或 `pragma protect begin_protected` 标记，当前策略只允许显式选择 VCS，保留原始文件；标记检查不是密码学鉴定，也不解析 `include`、嵌套 filelist 或宏。只对明文 wrapper 生成拓扑。受保护 IP、仿真日志及内部路径不要发送给外部模型。

- `simulation` 选择 `vcs`，`flags.vcs` 为额外编译参数数组；编译目录不同于项目目录，建议绝对路径。`interactive` 独立配置，要求 wrapper 支持逐拍 stdin/stdout，不要把工具 banner 当作采样。
- `uvs` 为站点适配器协议，不能直接假设原生 UVS 参数与 VCS 一致。`tools.uvs` 接收最后一个参数 JSON，含 `top, files, parameters, defines, include_dirs`，在当前目录生成可运行的 `./simv`；不默认支持 VCS 专有加密格式。
- `synthesis=dc` 调用 `dc_shell -f <dc_script>`。项目 Tcl 在输出目录运行，读取 `UARCH_TOP`、`UARCH_PARAMS`（JSON）、`UARCH_VARIANT`，向 `UARCH_METRICS` 指定的新文件写非空 JSON 对象。工艺库、约束、单位和错误检查由站点脚本负责，不能直接把 DC 指标放入 Yosys 代理指标比较图。商业后端尚待内网实测。

## 推断点与复验

`submission.json` 可选 `inferences` 数组，单项如 `{"id":"reset.data","claim":"复位同拍 data 清零","evidence":"仅观察到初始复位","probe":"在 data 非零时复位"}`。保持 ID 稳定，便于跨模型修订比较。`agent collect` 校验字段及 ID 唯一性。`benchmarks.env_probe.check --check` 把提交说明、模型摘要、语料摘要及每个差异的观察值/预测值记录到 `evidence/<内容摘要>.json`，旧版无推断点的交付仍可复验。推断由 Agent 提出，工具给出反例；不自动将猜测标成已证明。
