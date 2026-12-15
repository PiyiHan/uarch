#!/usr/bin/env python3
"""Build a standalone HTML report from uarch records."""

import argparse
from collections import defaultdict
from html import escape
import json
from pathlib import Path
import shutil
import subprocess

from uarch import read_contract, validate
from uarch_topology import freshness, notes_for
from uarch_tree import LEVELS, checked_result, digest, digest_map, load, load_node, node_path


STYLE = """
:root{color-scheme:light;--paper:#f4f6f8;--ink:#182835;--sub:#41566a;--line:#d6e0e8;--accent:#006c66}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.55 system-ui,sans-serif}
main{max-width:1120px;margin:auto;padding:32px 24px 64px}header{border-bottom:2px solid var(--ink);padding-bottom:16px}
h1{font-size:clamp(25px,4vw,38px);letter-spacing:-.035em;margin:0}h2{font-size:23px;margin:0 0 12px}h3{font-size:16px;margin:18px 0 6px}
p{margin:6px 0 12px}nav{display:flex;gap:20px;flex-wrap:wrap;margin-top:14px}a{color:var(--accent)}
section{background:white;border:1px solid var(--line);border-radius:10px;margin-top:20px;padding:20px;scroll-margin-top:12px}
code,pre{font-family:ui-monospace,monospace}code{overflow-wrap:anywhere}pre{white-space:pre-wrap;overflow-wrap:anywhere}
.sub{color:var(--sub)}.badge{display:inline-block;border-radius:6px;background:#e2f2ef;color:#005b53;padding:1px 8px}
.badge.pending{background:#f7e8d3;color:#67410c}.scroll{overflow:auto}.diagram svg{display:block;margin:0 auto;max-width:none}
table{width:100%;border-collapse:collapse;text-align:left}th,td{border-bottom:1px solid var(--line);padding:9px 10px;vertical-align:top}
th{font-size:13px;background:#edf3f7}details{margin-top:12px}summary{cursor:pointer;font-weight:600;color:var(--accent)}
@media(max-width:600px){main{padding:20px 12px 40px}section{padding:14px}}
"""


def code(value):
    return f"<code>{escape(str(value))}</code>"


def table(headers, rows):
    if not rows:
        return '<p class="sub">暂无记录</p>'
    heading = "".join(f'<th scope="col">{escape(label)}</th>' for label in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table></div>'


def diagram(nodes, edges, direction):
    if not nodes or not shutil.which("dot"):
        return ""
    def quote(value):
        return json.dumps(value, ensure_ascii=False)

    ids = {key: f"n{index}" for index, key in enumerate(nodes)}
    statements = [f"digraph {{ rankdir={direction}; bgcolor=transparent; splines=polyline;",
                  'node [shape=box, style="rounded,filled", fillcolor="#edf5f6", color="#638694", fontname="Helvetica"];',
                  'edge [color="#537181", fontcolor="#314d5e", fontsize=10, fontname="Helvetica"];']
    for key, label in nodes.items():
        statements.append(f"{ids[key]} [label={quote(label)}];")
    for start, end, label in edges:
        statements.append(f"{ids[start]} -> {ids[end]} [label={quote(label)}];")
    statements.append("}")
    result = subprocess.run(["dot", "-Tsvg"], input="\n".join(statements), text=True, capture_output=True)
    start = result.stdout.find("<svg")
    if result.returncode == 0 and start >= 0:
        return f'<div class="scroll diagram">{result.stdout[start:]}</div>'
    return '<p class="sub">Graphviz 绘图失败，连接数据见下表。</p>'


def contract_view(path):
    if path is None:
        return '<p class="sub">暂无 contract。使用 --contract 指定文件。</p>'
    contract, _ = read_contract(path)
    report = validate(contract)
    metrics = {item["id"]: item for item in contract.get("metrics", [])}
    status = "可比较" if report["ready_for_comparison"] else "待确认"
    rows = []
    for item in contract["objectives"]:
        metric = metrics.get(item.get("metric_id"), {})
        options = {k:v for k,v in item.items() if k not in ('intent','metric_id','id')}
        rows.append((escape(item["intent"]), code(metric.get("id", "—")), code(json.dumps(options,ensure_ascii=False) if options else '—'),
                     escape(" · ".join(metric[k] for k in ("unit", "direction") if k in metric) or "—")))
    questions = "".join(f'<li>{escape(str(item.get("question", item["id"])))}</li>'
                        for item in contract["open_questions"])
    if questions:
        questions = f'<h3>待澄清问题</h3><ul>{questions}</ul>'
    questions += '<h3>测试点 · 关联用例（非覆盖率）</h3>' + table(('测试点', '验收要求', '用例'), [(code(point['id']), escape(point['requirement']), ', '.join(code(case['id']) for case in contract.get('test_cases', []) if point['id'] in case.get('points', [])) or '待补充') for point in contract.get('test_points', [])])
    scoring = escape(contract.get("scoring", "未指定"))
    raw = escape(json.dumps(contract, ensure_ascii=False, indent=2))
    return (f'<p>{code(contract["design"])} · 修订 {contract["revision"]} · '
            f'{code(contract["status"])} · {status}</p><p class="sub">规格 {code(contract["spec_ref"])}</p>'
            + table(("优化方向", "指标", "软偏好 / 权重", "单位与方向"), rows)
            + f'<p>评分规则（仅记录，不执行）：{scoring}</p><h3>评估指标</h3>'
            + table(("指标", "场景", "层级", "数值门禁", "测量口径"), [(code(item["id"]), code(item["scenario_id"]), code(", ".join(item.get("levels", ["全部"]))),
                     code(json.dumps(item["gate"]) if "gate" in item else "—"), escape(str(item.get("definition", "—")))) for item in contract.get("metrics", [])])
            + '<h3>硬性约束</h3>'
            + table(("约束", "来源"), [(code(item["id"]), escape(str(item.get("spec_section", "—"))))
                                      for item in contract["constraints"]]) + questions
            + f'<details><summary>查看完整 contract</summary><pre>{raw}</pre></details>')


def tree_view(records, selected):
    nodes = {name: f'{name}\n{record["level"]}' for name, record in records.items()}
    edges = [(record["parent"], name, "") for name, record in records.items() if record["parent"] in nodes]
    rows = []
    def history(record, key):
        entries = record.get(key, [])
        return '<br>'.join(code(item['action']) + ' ' + escape(item['reason']) +
                          (' · ' + escape(item['source']) if item.get('source') else '')
                          for item in reversed(entries)) or '—'
    for name, record in records.items():
        if record.get('designer_decisions'):
            nodes[name] += '\nDesigner: ' + record['designer_decisions'][-1]['action']
        snapshot = record["snapshot"]
        state = f'冻结 · {snapshot["sha256"][:10]}' if snapshot else "工作中"
        label = f'{code(name)} <span class="badge">当前</span>' if name == selected else code(name)
        rows.append((label, code(record["level"]), code(record["parent"] or "—"),
                     escape(record["intent"] or "—"), code(state),history(record,"designer_decisions"),history(record,"agent_recommendations")))
    return diagram(nodes, edges, "TB") + table(("节点", "层级", "父节点", "设计意图", "快照", "设计师决定（最新在前）", "Agent 建议"), rows)


def scope_view(objects):
    # Bit numbers in Yosys JSON are local to the containing module.
    nodes, drivers, sinks = {}, defaultdict(set), defaultdict(set)
    for key, obj in objects.items():
        kind, name = key.split(":", 1)
        leaf = name.rpartition("/")[2]
        if kind == "port":
            nodes[key] = f'{leaf}\n{obj["direction"]} · {obj["width"]}b'
            targets = {leaf: obj["bits"]}
            directions = {leaf: obj["direction"]}
            drive = "input"
        elif kind == "instance":
            nodes[key] = f'{leaf}\n{obj["type"]}'
            targets = obj.get("connections", {})
            directions = obj.get("port_directions", {})
            drive = "output"
        else:
            continue
        for port, bits in targets.items():
            direction = directions.get(port)
            endpoint = key, port
            for bit in bits:
                if isinstance(bit, int):
                    if direction in (drive, "inout"):
                        drivers[bit].add(endpoint)
                    if direction in ({"input": "output", "output": "input"}[drive], "inout"):
                        sinks[bit].add(endpoint)
    connections = defaultdict(set)
    for bit, sources in drivers.items():
        for source in sources:
            for target in sinks[bit]:
                if source[0] != target[0]:
                    connections[source, target].add(bit)
    edges, connection_rows = [], []
    def endpoint(value):
        return code(f"{value[0]} · {value[1]}")

    for (source, target), bits in sorted(connections.items()):
        label = f'{source[1]} → {target[1]} · {len(bits)}b'
        edges.append((source[0], target[0], label))
        connection_rows.append((endpoint(source), endpoint(target), str(len(bits))))
    if len(nodes) > 45 or len(edges) > 90:
        groups = {}
        for key, label in nodes.items():
            cell_type = objects[key].get("type", "")
            if cell_type.startswith("$"):
                group = "state" if "dff" in cell_type.lower() or "latch" in cell_type.lower() else "logic"
                groups[key] = group
            else:
                groups[key] = key
        group_nodes = {key: label for key, label in nodes.items() if groups[key] == key}
        for group, label in (("state", "时序状态"), ("logic", "组合逻辑")):
            count = sum(value == group for value in groups.values())
            if count:
                group_nodes[group] = f"{label}\n{count} 个单元"
        bundled = defaultdict(set)
        for (source, target), bits in connections.items():
            start, end = groups[source[0]], groups[target[0]]
            if start != end:
                bundled[start, end].update(bits)
        edges = [(start, end, f"{len(bits)}b") for (start, end), bits in sorted(bundled.items())]
        nodes = group_nodes
        legend = '<p class="sub">图中合并了综合前的组合单元与时序单元。展开连接表查看端口级明细。</p>'
    else:
        legend = ""
    graph = legend + diagram(nodes, edges, "LR")
    return graph + '<details><summary>本层连接</summary>' + table(('来源','接收端','共享位数'), connection_rows) + '</details>'


def hierarchy_view(objects, top):
    scopes = defaultdict(dict)
    for key, obj in objects.items():
        scope = key.split(':', 1)[1].rpartition('/')[0]
        scopes[scope][key] = obj

    def display(scope):
        content = [scope_view(scopes[scope])]
        for key in sorted(scopes[scope]):
            kind, name = key.split(':',1)
            if kind == 'instance' and name in scopes:
                content.append(f'<details><summary>子模块 {code(name)}</summary>{display(name)}</details>')
        return ''.join(content)

    return display(top)


def topology_view(store, node):
    path = node_path(store, node) / "structure.json" if node else None
    if path is None or not path.is_file():
        return '<p class="sub">暂无结构。运行 topology extract 后重新生成报告。</p>'
    structure = json.loads(path.read_text(encoding="utf-8"))
    state = freshness(structure, path.parent / "work")
    status = {"current": "列出的 RTL 文件与提取时一致",
              "stale": "列出的 RTL 文件已变更，请重新提取",
              "unknown": "旧版提取记录没有源码摘要，请重新提取"}[state]
    top = structure["top"]
    objects = structure["objects"]
    notes = notes_for(store, node, structure)
    graph = hierarchy_view(objects, top)
    note_rows = [(code(note["object"]), escape(note["note"]), code(note["node"]),
                  f'<span class="badge {"pending" if note["status"] != "attached" else ""}">'
                  f'{escape(note["status"])}</span>') for note in notes]
    note_rows = table(("结构对象", "注释", "来源节点", "绑定状态"), note_rows)
    object_rows = [(code(key), code(obj.get("type", obj.get("direction", "—"))),
                    str(obj.get("width", "—")), code(obj.get("source", "—"))) for key, obj in objects.items()]
    return (f'<p>节点 {code(node)} · 顶层 {code(top)} · {len(objects)} 个结构对象</p>' + graph
            + f'<p class="sub">{status} · 结构摘要 {code(structure["sha256"][:12])}</p>'
            + '<details><summary>提取输入与文件摘要</summary>'
            + table(("RTL 文件", "SHA-256"), [(code(name), code(digest))
                       for name, digest in structure.get("source_hashes", {}).items()])
            + '</details><h3>设计师注释</h3>' + note_rows
            + '<details><summary>全部层次对象</summary>' + table(("对象", "类型或方向", "位宽", "源码位置"), object_rows) + '</details>')



def assessment_view(store, records):
    rows = []
    for name, record in records.items():
        path = node_path(store, name) / 'assessment.json'
        if path.is_file():
            item = load(path)
            if not record['snapshot'] or item.get('snapshot') != record['snapshot']['sha256']:
                raise ValueError(f'{name}: stale assessment')
            rows.append((code(name), *(escape(str(item.get(k, '—'))) for k in
                         ('area', 'timing', 'power', 'assumptions', 'recommendation'))))
    return table(['节点', '面积', '时序', '功耗', '前提', '建议'], rows) if rows else ''


def project_view(store, records, project, contract):
    cfg = load(project)
    groups = defaultdict(dict)
    rows, details, synthesis = [], [], []
    for node, record in records.items():
        directory = store/node
        job = load(directory/'job.json') if (directory/'job.json').is_file() else {}
        state = job.get('status', '—')
        check = load(directory/'check.json') if (directory/'check.json').is_file() else {}
        outcome = check.get('status','未运行')
        snapshot = (record.get('snapshot') or {}).get('sha256')
        if outcome == 'failed' and check.get('error'):
            details.append('<details><summary>' + code(node) + ' · 验收失败</summary><pre>' + escape(check['error']) + '</pre></details>')
        if outcome == 'passed':
            try:
                result = checked_result(directory, record, check)
                if (check['contract'] != digest(contract) or check['command'] != cfg['check']
                        or set(cfg.get('verification_files',[])) != set(record.get('verification_files',{}))):
                    raise ValueError('project settings changed')
            except (OSError,ValueError):
                outcome = '记录失配'
            else:
                if 'fast_rtl' in check:
                    fast = check['fast_rtl']
                    synthesis.append((code(node), *(code(fast[k]) for k in ('top','params','lint','generic_cells','flops','path_depth','yosys_version'))))
                data = load(result)
                workloads = data.get('workloads')
                if (isinstance(workloads, dict) and workloads
                        and all(isinstance(item, dict) and all(isinstance(v, dict) for v in item.values())
                                for item in workloads.values())):
                    groups[record['level'], digest_map(check.get('environments',[])), tuple(sorted(workloads))][node] = workloads
                details.append('<details><summary>' + code(node) + ' · 独立检查结果</summary><pre>'
                               + escape(json.dumps(data,ensure_ascii=False,indent=2)) + '</pre></details>')
        attempts = sorted(directory.glob('preflight-*/evidence.json'), key=lambda f:f.stat().st_mtime_ns)
        if attempts:
            entries = [load(file) for file in attempts]
            history = [(code(i), code(entry['status']), code(entry['attempt']),
                        code(', '.join(h[:12] for h in entry['inputs'].values())))
                       for i,entry in enumerate(entries,1)]
            details.append('<details><summary>' + code(node) + ' · Worker 自检记录</summary>'
                           + table(['轮次','状态','记录','文件摘要'],history) + '</details>')
        if (directory/'handoff.json').is_file():
            handoff = load(directory/'handoff.json')
            details.append('<details><summary>' + code(node) + ' · Worker 自述（非验收结论）</summary><pre>'
                           + escape(json.dumps(handoff,ensure_ascii=False,indent=2)) + '</pre></details>')
        budget = job.get('budget',{})
        used = f"{len(attempts)} / {budget.get('max_checks', '∞')}" if job else '—'
        rows.append((code(node),code((snapshot or '—')[:12]),code(state),code(used),code(outcome)))
    summary = table(['节点','冻结快照','任务','自检 / 上限','独立检查'],rows)
    if synthesis:
        summary += '<h3>快速综合 · 通用映射，非签核</h3>' + table(['节点','顶层','参数','Lint','单元','触发器','逻辑深度','版本'], synthesis)
    fields = load(contract).get('metrics', [])
    summary += workload_view(groups, fields)
    return summary + ''.join(details)


def workload_view(groups, fields):
    """Only compare independently checked results with the same environment and case IDs."""
    summary = ''
    for (level, env, keys), candidates in groups.items():
        primary = 'public' if 'public' in keys else keys[0]
        holdout = [key for key in keys if key != primary]
        summary += f'<h3>{code(level)} · 环境组 {code(env[:12])} · {code(primary)} / 其余 {len(holdout)} 组最坏值</h3>'
        summary += '<p class="sub">按指标分别取最坏值，不代表同一组流量。检查通过不代表优化目标达标。</p>'
        metrics = []
        changes = []
        candidates = dict(sorted(candidates.items(), key=lambda pair: pair[0] != 'baseline'))
        for field in fields:
            if level not in field.get("levels", LEVELS):
                continue
            scenario, name = field['scenario_id'], field['id']
            worst = max if field['direction'] == 'minimize' else min
            direction = '↓ 越低越好' if field['direction'] == 'minimize' else '↑ 越高越好'
            row = [code(scenario), code(name), code(field['unit']), direction]
            reference = None
            for candidate, workloads in candidates.items():
                samples = [workloads[k].get(scenario, {}).get(name) for k in [primary, *holdout]]
                if not all(type(v) in (int, float) for v in samples):
                    row.append('—')
                else:
                    value = samples[0]
                    row.append(code(f'{value} / {worst(samples[1:], default="—")}'))
                    if candidate == 'baseline':
                        reference = value
                    elif reference is not None and value != reference:
                        diff = value - reference
                        ratio = f' ({100 * diff / abs(reference):+.1f}%)' if reference else ''
                        better = (diff < 0) == (field['direction'] == 'minimize')
                        changes.append((code(candidate), code(f'{scenario}.{name}'), code(f'{reference} → {value}'),
                                        code(f'{diff:+}{ratio}'), '改善' if better else '退化'))
            metrics.append(row)
        if changes:
            summary += f'<h3>相对 baseline 的变化 · {code(primary)}</h3>' + table(
                ['候选', '场景.指标', '基线 → 候选', '差值', '按指标方向'], changes)
        summary += table(['场景','指标','单位','方向', *candidates], metrics)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--store", type=Path, default=Path(".uarch/tree"))
    parser.add_argument("--node")
    parser.add_argument("--only-node", action="store_true")
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--output", type=Path, default=Path(".uarch/report.html"))
    args = parser.parse_args()
    store = args.store.resolve()
    records = {}
    try:
        for path in sorted(store.glob("*/node.json")):
            if path.parent.name.startswith("."):
                continue
            name = path.parent.name
            if args.only_node and name != args.node:
                continue
            record = load_node(store, name)
            manifest = path.parent / "snapshot" / "manifest.json"
            record["snapshot"] = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else None
            records[name] = record
        node = args.node or next((key for key in records if (store / key / "structure.json").is_file()), None)
        if node and node not in records:
            raise ValueError(f"unknown node: {node}")
        contract = args.contract
        if contract is None and node and records[node]["contract"]:
            contract = store / node / "contract.json"
        sections = (("contract", "设计 Contract", contract_view(contract)),
                    ("tree", "搜索树", tree_view(records, node)),
                    ("topology", "RTL 拓扑", topology_view(store, node)))
        exploration = assessment_view(store, records)
        if exploration:
            sections += (("experiments", "PPA 预估 · 非实测", exploration),)
        if args.project and contract:
            sections = (("evidence", "验收与指标对比", project_view(store,records,args.project,contract)),) + sections
    except (OSError, ValueError) as error:
        parser.error(str(error))
    title_text = escape(load(contract)['design']) if contract else 'uarch'
    navigation = "".join(f'<a href="#{key}">{title}</a>' for key, title, _ in sections)
    content = "".join(f'<section id="{key}"><h2>{title}</h2>{body}</section>' for key, title, body in sections)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title_text} · uarch 设计报告</title><style>{STYLE}</style></head>
<body><main><header><h1>{title_text} · uarch 设计报告</h1><nav aria-label="报告章节">{navigation}</nav></header>{content}</main></body></html>\n''',
                           encoding="utf-8")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
