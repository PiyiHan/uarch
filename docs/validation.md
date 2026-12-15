# 验证入口与结果解释

在仓库根目录运行。需要 Python 3、Icarus/VVP、Verilator、Make、C++、带 Slang 的 Yosys；Graphviz 可选。先运行 `./uarch eda doctor`。不要把外部评测器的返回值当作设计师批准。

## 可复现回归

```sh
# 框架、仲裁器和输入切片；默认跳过耗时的六设计集成用例
PYTHONPATH=engine python3 -B -m unittest discover -s tests -v
# 增加六个设计的真实编译、仿真、综合、报告和 ID Queue 反例
UARCH_INDUSTRIAL=1 PYTHONPATH=engine python3 -B -m unittest discover -s tests -v
# 不经过框架，单独核对评测器；仅仿真可加 --sim-only
python3 -B benchmarks/run_all.py --output-root "$(mktemp -d)/suite"
ruff check --no-cache engine tests benchmarks
git diff --check
```

[工业设计集成测试](../tests/test_industrial.py) 读取 [SUITE](../benchmarks/run_all.py)，仅写临时副本，不依赖旧工作区或云端模型。六个设计的来源、许可证、默认参数和评测指标见[套件说明](../benchmarks/README.md)。工具版本变化可能影响结构统计，测试不锁死综合数字。

| 输入 | 检验内容 | 不能推出的结论 |
| --- | --- | --- |
| 完整套件 | 每个评测器运行自检 TB、扁平化综合和结构检查 | 所有参数与协议分支均已覆盖 |
| 仅 Spec、仅 RTL、Spec + TB、Spec + RTL、RTL + TB | 六个设计各五种切片；检查材料清单、排除项、缺清单不建树 | 30 个切片均已生成新设计 |
| 仅 RTL，主控另持评测器 | 用临时 Manifest 冻结后清空导入目录，仅用快照跑 `project check` 和报告；评测目录没有参考 RTL | 已恢复原始需求或已验证模型隔离 |
| 故障 ID Queue | 在派生节点禁用查询授权，必须报握手错误且不可导出 | 其他模块无漏检 |

### 2026-12-15 本机复验

完整套件及框架的 RTL-only 路径均通过六个设计。发现 ID Queue 旧 TB 只检查已经获准的查询：禁止所有查询仍然 PASS，查询计数为 0。当前 TB 从参考队列和请求独立推导授权；同一故障在 cycle 5 被拒绝。原始 DUT 通过 2,543 拍、872 次入队、857 次出队和 1,320 次查询，含中途清空。未修改上游 RTL。

另做了一次人工补件实验：只向新工作区导入 ID Queue 规格，另写紧凑移位队列、并行选头变体和两端口小容量定向 TB，再接回独立评测器。两版均通过定向验证和套件默认配置；并行实现未改善本次通用综合的逻辑深度。该实验不属于仓库回归，不依赖保留本地工作区。实施者此前已查看原设计和 TB，不是盲测，也没有派发真实 OpenCode 会话。

## 其他验证边界

- [仲裁器](../benchmarks/rr_arbiter/specs/arbiter_performance.md) 验证同一 DUT 的两种闭环场景、留出流量和跨层检查。不要用这套指标解释其他设计。
- [环境夹具](../benchmarks/env_probe/check.py) 用明文和编译库对比端口采样，不是加密 SV 解密验证。商业流程仅测试接口，待在授权环境实测。
- 框架的自动化 job 测试用本地替身验证权限配置、预算、自检、收集与取消，不证明真实模型的搜索质量。下一轮可将只看规格的 Worker 与只看已有 RTL 的 Worker 分开，固定独立验收条件后比较。

## 评测器复核

见[规格差异与额外探针](benchmark-review.md)。默认通过不表示扩展探针通过。
