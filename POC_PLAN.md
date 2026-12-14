# `uarch` 第一版实施计划

设计师通过主 Agent 设定目标、补充约束、审阅候选和选择基线。主 Agent 通过 CLI 读取项目、保存决策、派生候选、调用 worker 并汇总证据。CLI 管理项目状态和运行记录，worker 在分配的工作区执行任务。首个集成用例采用 [N:1 round-robin 仲裁器](specs/rr_arbiter.md)，验证交互、记录和执行是否能贯通。

## 1. 顶层设计 contract

每个项目有一份可版本化的 `contract.json`。MVP 记录功能规格引用、硬性约束、优化方向、评估场景、指标和未决问题。硬性约束决定是否达标，优化目标决定如何比较达标候选。每个指标明确场景、单位、比较方向，必要时明确门槛。JSON 提供给 CLI 使用，主 Agent 从中生成面向设计师的摘要。

当设计师说「公平性要好」时，主 Agent 先记下原话和待澄清的问题。探索任务可以据此收集数据。准备比较候选时，主 Agent 提议要覆盖的场景、等待时间的计量方式，以及该目标应是门槛还是排序项，再把设计师确认的决定写入新版本。例如，规格中的公平性约束可以继续按成功握手计数，而优化目标关注间歇请求撞上持续竞争时的最坏等待拍数。后者需要定义流量、反压和请求注入方式，才能重现比较。

contract 草稿和已确认版本分别记录。每次运行引用实际使用的 contract 版本、源码快照、场景和工具配置。目标从时序转向面积时，主 Agent 提交目标差异，请设计师确认时序是否保留为门槛。若新目标只改变已有指标的排序，可以复用原测量。若场景、测量配置或约束变化，则基于适用性决定重跑哪些结果。旧结果保留其原始版本标识。

仲裁器提供 [方向草稿](contracts/rr_arbiter.draft.json) 和 [细化提案](contracts/rr_arbiter.proposal.json)。其中的场景和指标供讨论，保留 `draft` 状态。

## 2. 主 Agent 通过 CLI 编排并行候选

通用 CLI 提供 `contract`、`tree`、`agent run` 和 `topology`。验证、综合和策略测量由候选任务调用项目自己的命令。框架通过节点记录和任务产物关联结果。

- 主 Agent 给出候选假设、父快照、contract 版本和可编辑范围。`tree fork` 从同一父快照创建独立工作区，也记录每个子节点的策略参考或目标。受保护文件以快照摘要检查。
- `agent run --node` 将候选的工作区、层级和任务交给 OpenCode，并同步返回会话结果。主控现在可通过 `job start/status/collect/cancel` 在独立工作区异步派发，使用 `project check/report` 汇总项目证据。各任务独立写出产物，主 Agent 在读取时聚合。设计师通过主 Agent 发起、查看或停止探索。
- 若候选改变算法，先按共同工作负载评估功能约束和策略指标，再为选中的策略冻结参考模型。现有仲裁器规格包含固定的 round-robin 选胜规则。比较不同仲裁策略时，先由设计师确认跨策略共用的协议与合法性要求，再为各策略绑定各自的选胜规则。若只改 RTL 结构且仍遵循相同周期契约，复用参考模型做逐拍对拍。主 Agent 汇报各候选的证据，设计师确认基线选择。

## 3. 拓扑和设计师注释

工具从指定顶层和节点工作区的 RTL 生成 `structure.json`，记录实例、端口、连线、可见具名信号及其位宽。独立的 `render_report.py` 从 JSON 生成 HTML，有 Graphviz 时嵌入 SVG。解析出的事实由工具重建。主 Agent 通过 `topology annotate` 将设计师的注释保存在独立文件里，按层次路径和对象类型绑定到实例、端口或信号，并记录它所依据的结构快照。注释可以描述 FIFO 的职责、背压关系，或者解释命名约束。实例改名或删除后，工具标记失配，主 Agent 确认新绑定后再更新。worker 的任务输入携带当前有效的注释。必须保留的名称或连接规则写入 contract，工具在相应的源码、结构或仿真阶段检查。

本地双实例原型已验证 `read_slang --keep-hierarchy`、`proc` 和 `write_json` 可以导出实例、具名中间线、端口方向和 `$dff` 连接。

## 4. 实施顺序和验收

1. **Contract 纵切。** 实现 `contract show`、`validate` 和 `diff`，用两个仲裁器草稿演练一次目标细化。JSON 输出让主 Agent 能汇报新增指标、仍待确认的问题，以及当前版本是否具备候选排序所需信息。主 Agent 将设计师补充的内容写为草稿，校验后保存确认版本，后续 job 显式引用该版本。把一个可执行的公平性场景接到现有 Python 模型，生成带场景版本和单位的度量结果。
2. **派发和记录。** 实现最小 `tree fork` 和 `job submit/status`，由主 Agent 发一次包含两个同父候选的批次。先用 Python 策略任务验证并行目录、独立运行记录和同配置比较，再接真正的 worker 后端。
3. **RTL 回归与综合。** 实现扫描式 baseline RTL 和可重放的 Verilator 对拍。固化基线后，在同一周期契约下派发两种实现，收集结构差异和同配置的 Yosys 综合代理指标。用缺少停顿锁定的候选检验回归能否拒绝并定位首次分歧。
4. **设计师审阅。** 从主 Agent 查看两个候选、结构和注释、指标及证据，记录设计师的基线选择。再演练一次目标换序，检查已有运行是否可复用。失败用例支持按需导出波形。

## 当前状态

| 工作项 | 已验证的行为 | 待完成 |
| --- | --- | --- |
| Contract | 草稿读取、校验、版本差异和场景测量。16 次探测的最大等待为 6 拍 | 主 Agent 根据设计师回答写入确认版本，并将确认过程接进项目入口 |
| 分层管理 | 冻结父快照、同父派生、查看层级与独立工作区 | 已演练同父双 worker 并行派发和独立验收。仍需记录设计师的晋升决定并将批次整理为可重复入口 |
| OpenCode | 指定免费模型完成真实单会话连接测试。节点工作目录和层级传递通过模拟后端测试 | 真实 worker 已编辑 RTL 并生成工具结果，但会话退出超时。已加入事件保存和可选超时，仍需用完整任务复验正常收尾 |
| 拓扑与报告 | 提取具名对象和连接、继承注释、标记改名失配。独立 HTML 展示 contract、搜索树、拓扑、注释与可选 benchmark 结果 | 大设计的逐实例交互、注释重绑定工作流 |
| 仲裁器回归 | 扫描与分段优先两版在 `N / DATA_W` 为 `1/1`、`3/8`、`8/32` 时逐拍通过。关闭停顿锁定后在定向用例的 cycle 2 分歧 | 自动导出波形与形式等价验证 |
| 综合 | `N=8, DATA_W=32` 下两候选用同一 Yosys 配置生成单元数、触发器数与逻辑深度 | Liberty、时序约束、STA、功耗以及项目签核 |

本地仲裁器工程链路已从功能规格跑到参考模型、RTL 回归和综合代理指标。双 worker 编排已完成候选生成、独立回归与综合对照。会话正常退出和设计师晋升决定仍待验证。运行说明见 [README](README.md)。

## 当前命令

### Contract

`show` 返回原始 contract 数据。`validate` 检查字段、引用关系和比较准备状态。`diff` 返回同一设计的两份 contract 中变化的顶层字段及其前后值。例如换了场景时，主 Agent 可看到需要重新评估的指标。两版 contract 是演练草稿。仲裁器场景由 benchmark 模块独立运行。

```sh
./uarch.py contract show contracts/rr_arbiter.draft.json
./uarch.py contract validate contracts/rr_arbiter.draft.json
./uarch.py contract diff contracts/rr_arbiter.draft.json contracts/rr_arbiter.proposal.json
python3 -m benchmarks.rr_arbiter.scenario contracts/rr_arbiter.proposal.json
```

### 节点与 worker

`init` 从指定设计目录创建根节点，可以选择 L0 至 L3 作为入口。`freeze` 固化当前工作区内容。`fork` 从冻结父节点复制独立工作区，子节点可留在同层或进入下一层。`inspect` 返回父节点、层级、子节点、contract、工作区和快照摘要。请把设计源码放在独立目录，使它不包含节点存储目录。可用 `--store` 将节点存储放到项目之外。

```sh
./uarch.py tree init baseline --level L2 --source path/to/design
./uarch.py tree freeze baseline
./uarch.py tree fork candidate --parent baseline --level L3 --intent '试验并行选择结构'
./uarch.py tree inspect candidate
./uarch.py agent run --node candidate --task /path/to/task.md --dry-run
```

去掉 `--dry-run` 后 `agent run` 同步运行 OpenCode。`--node` 从节点记录自动带入工作目录和任务上下文，`--cwd` 可用于独立任务。若还要继续修改已冻结节点，请在同层派生新节点。快照是本地文件副本，目录隔离提供独立编辑空间。

### 拓扑

```sh
./uarch.py topology extract baseline --top top rtl/top.sv
./uarch.py topology show baseline
./uarch.py topology annotate baseline 'instance:top/u_fifo' '这里负责吸收下游反压'
```

`extract` 读取节点工作区，`show` 返回最近一次提取结果。结构改动通过修改 RTL 并重新提取来反映。对子节点重新提取后，继承的注释会标记为 `attached`、`changed` 或 `missing`。信号连线使用各层级内的网表位编号，重新编号可能使注释进入 `changed` 状态，需要核对。

## 下一轮验证的实施顺序

1. **失败波形重放**。让 benchmark 保存首次分歧周期、候选源码摘要、参数和激励路径。增加一个复用原始 trace 的重放选项，只在请求时生成 VCD 或 FST。用停顿锁定故障验收，确认报告中的分歧周期和波形中的选胜变化对应。
2. **形式等价**。先用 EQY 检查保持逐拍接口的候选。固定参考与候选的参数、复位条件和环境假设，覆盖 `N=1,3,8`。报告区分证明通过、反例、超时和仅有界检查。将停顿锁定故障加入负例，并明确四态仿真和形式初态的口径。
3. **库映射与 STA**。选定一份可复现的 Liberty 库与时序角，固定时钟和 I/O 约束。输出映射面积、关键路径、最差裕量和未约束路径。先对同一组仲裁器候选比较，检验当前通用单元数和逻辑深度的排序在真实约束下是否成立。

HTML 结构图是指定顶层经过 Yosys/Slang 展开和 `proc` 后的视图。报告列出显式 RTL 输入文件的摘要和生成报告时的匹配状态。完整依赖追踪应进一步覆盖 `include`、参数、宏、工具版本和脚本配置。注释来自设计记录，聚合图保留端口级明细供核对。


## 2026-12-14 · 首次无历史主控验收

OpenCode 新会话按项目 Skill、README、测试 contract 和现有样例派发一个 worker 做扫描索引收窄。完成独立复验与 HTML 对照，未修改框架或晋升基线。实际观察到主控查阅 benchmark 源码、用短 Python 命令检查输出，并查找其他实验的提交样例；工作目录没有形成权限边界。原提交把清单自身列入 artifacts，旧收集器拒绝，现已支持忽略自引用且要求至少一个真实文件。外层 CLI 等待 275 秒后超时，后端最终成功。后续用 `agent status` 核对后端状态，`agent collect` 校验交付，独立验收再决定是否晋升。

仍需内网完成：授权 VCS 对真实 vendor protected IP 的冒烟测试、UVS 站点 adapter、DC 工艺与约束 Tcl。外部模型只使用可外发的公开示例，不允许访问内部 IP、日志与受限环境；目录隔离不代替权限管理。
