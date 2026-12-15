# 六个设计的评测边界（2026-12-15）

依据[本仓库来源表](../benchmarks/README.md)和本地实现审阅；未逐文件比对上游版本。六份 `spec.md` 都是补写的。ID Queue 和 Omega 的 TB 是改写版，另外四个主 TB 是补写的；AXI 辅助 RAM 为上游文件。不要把这里的发现归给上游验证套件。

## 三项可复现的规格差异

在仓库根运行。下面各探针独立使用；最后三个命令在本机所带基线下**预期非零**。`verify.py` 默认的 PASS 只覆盖默认测试，不等于这些额外要求也已通过。不要以基线为由自行放宽需求。

```sh
D=$(mktemp -d)
python3 -B benchmarks/axi_crossbar/verify.py --sim-only --output "$D/axi"
python3 -B benchmarks/opentitan_hmac/verify.py --sim-only --output "$D/hash"
"$D/axi/sim/obj/Vtb_axi_crossbar" +strict_decerr
"$D/hash/sim/obj/Vtb_opentitan_hmac" +strict_done
"$D/hash/sim/obj/Vtb_opentitan_hmac" +sparse_mask
```

- AXI §3.5：未映射四拍写，在 beat 1 已观察到 BVALID，早于最后一拍 W 握手。普通测试等到 W 发完才接收 B，只验证响应内容。若把规格作为硬约束，要修写响应时序；不要用这个基线作为逐拍正确性判据。
- HMAC §3.4：空消息在 `hash_done_o` 有效周期采样摘要不匹配，随后一个边沿后读取正确。默认测试检查后者和单拍脉宽。需明确完成信号与数据采样关系。
- HMAC §3.3：用 `0x61006263` 和 `1011` 表达 `abc` 时摘要错误。所带 packer 假定连续掩码；正常连续的 `1110` 能通过。应由设计师决定支持稀疏掩码还是限制合法输入。未证明 abort 后无残留。

## 其余检查及尚未覆盖的风险

- AXI Crossbar：增加全局超时和部分写的 BID、BRESP、RID、RRESP、RLAST 检查。并发场景有周期记录，但未证明同 ID 跨目的端排序、访问控制和全部并发上限。
- AXIS RAM Switch：增加停顿稳定、逐拍 ID、目的与末拍用户位检查。原 TB 只使用低目的位 0；不能证明非零透传。已对照 RTL 修订默认路由失败、超长帧和反压描述。TB 存储深度 128/16 与综合 64/8 不同，不能把两组数字视为同一个参数点。多位坏帧掩码语义还需确认。
- ID Queue：独立推导三种授权，检查空读、查询、Cut 配置。主评测仍以 16 项全带宽单查询为主；空表和同拍复用的角落参数需额外 TB。
- Omega：原来先检查输出再登记输入，不支持合法的零延迟直通；已调整同拍顺序。驱动按握手推进，不再比较相邻 payload 是否变化。默认 8×8 带寄存器，不证明任意 Radix、公平性或 flush 行为。
- Wormhole：已消除用相邻 flit 数值判断是否发送的依赖。现有激励检查转向、停顿和包完整性；有限拥塞测试不能证明无饥饿，随机反压不足以证明连续满带宽。

## 用已有 TB 与新增 TB 做分工

`worker_checks` 是公开迭代入口，`check` 是主控验收入口，两者都可运行多个 TB。由主控核准脚本、登记 `verification_files` 后冻结。已有 TB 可以留出；Agent 新增 TB 先审阅再加入固定验收，不能让改 DUT 的 Worker 同时改判据。脚本必须在失败时非零退出；关键数值再设 `gate`。尝试一次错误实现，确认 TB、脚本、框架三层都能拒绝它。
