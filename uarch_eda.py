"""EDA boundary: build/run simulation, synthesize, and extract netlists.

UARCH_EDA_CONFIG points at a trusted, local JSON file. Never use shell=True.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def config():
    path = os.getenv('UARCH_EDA_CONFIG')
    cfg = json.loads(Path(path).read_text()) if path else {}
    if not isinstance(cfg, dict) or not isinstance(cfg.get('tools', {}), dict):
        raise ValueError('invalid EDA config')
    return cfg


def tool(name):
    exe = config().get('tools', {}).get(name, 'dc_shell' if name == 'dc' else name)
    if not isinstance(exe, str) or not exe:
        raise ValueError(f'invalid executable for {name}')
    return exe


def run(argv, cwd, log=None, timeout=None):
    proc = subprocess.run(argv, cwd=cwd, text=True, timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if log is not None:
        log.write_text(proc.stdout, encoding='utf-8')
    if proc.returncode:
        detail = f'see {log}' if log else proc.stdout[-1500:]
        raise ValueError(f'{argv[0]} exited {proc.returncode}: {detail}')
    return proc.stdout


def envelope(path):
    # Detect markers, not cryptographic validity. Never print the protected body.
    forms = {'protected128': 'vcs128', 'protected': 'vcs',
             'pragma protect begin_protected': 'pragma'}
    found = set()
    current = None
    with path.open('rb') as src:
        for line in src:
            if not line.lstrip().startswith(b'`'):
                continue
            directive = ' '.join(line.decode('ascii', 'ignore').split('//')[0].strip()[1:].split())
            if directive in forms:
                if current:
                    raise ValueError(f'nested protected block: {path.name}')
                current = directive
                found.add(forms[current])
            elif directive in ('endprotected128', 'endprotected', 'pragma protect end_protected'):
                if current != directive.replace('end_protected','begin_protected').removeprefix('end'):
                    raise ValueError(f'unmatched end marker: {path.name}')
                current = None
    if current:
        raise ValueError(f'unclosed protected block: {path.name}')
    return sorted(found)


def sim_plan(top, files, work, params=None, defines=(), backend=None, include_dirs=()):
    cfg = config()
    backend = backend or cfg.get('simulation', 'verilator')
    files = [Path(f).resolve(strict=True) for f in files]
    formats = sorted({fmt for f in files for fmt in envelope(f)})
    if formats and backend != 'vcs':
        raise ValueError(f'{formats}: select the authorized VCS flow explicitly; no fallback')
    if not isinstance(cfg.get('flags', {}), dict):
        raise ValueError('flags must map backend to argv')
    flags = cfg.get('flags', {}).get(backend, [])
    if not isinstance(flags, list) or not all(isinstance(x, str) for x in flags):
        raise ValueError('EDA flags must be an array of strings')
    params = params or {}
    if backend == 'uvs':
        if 'uvs' not in cfg.get('tools', {}):
            raise ValueError('configure tools.uvs as a site adapter, not an assumed vendor CLI')
        # The site adapter accepts a JSON request and creates ./simv in cwd.
        request = dict(top=top, files=list(map(str, files)), parameters=params,
                       defines=list(defines), include_dirs=[str(Path(d).resolve()) for d in include_dirs])
        return dict(backend=backend, formats=formats, cwd=str(work.resolve()),
                    build=[tool('uvs'), *flags, json.dumps(request)], launch=['./simv'])
    if backend == 'verilator':
        args = ['--binary','--timing','-j','2','--Mdir','obj','--top-module',top]
        args += [f'-G{k}={v}' for k,v in params.items()]
        launch = [f'./obj/V{top}']
    elif backend == 'iverilog':
        args = ['-g2012','-s',top,'-o','sim'] + [f'-P{top}.{k}={v}' for k,v in params.items()]
        launch = [tool('vvp'),'sim']
    elif backend == 'vcs':
        args = ['-full64','-sverilog','-top',top,'-o','simv']
        args += [f'-pvalue+{top}.{k}={v}' for k,v in params.items()]
        launch = ['./simv']
    else:
        raise ValueError(f'unknown simulation backend: {backend}')
    args += [('+define+' if backend=='vcs' else '-D') + d for d in defines]
    args += [('+incdir+' if backend=='vcs' else '-I') + str(Path(d).resolve()) for d in include_dirs]
    return dict(backend=backend, formats=formats, cwd=str(work.resolve()),
                build=[tool(backend), *args, *flags, *map(str, files)], launch=launch)


def compile_sim(top, files, work, **kwargs):
    plan = sim_plan(top, files, work, **kwargs)
    work.mkdir(parents=True, exist_ok=True)
    run(plan['build'],work,work/'build.log')
    return plan['launch']


def interactive(top, sources, params, work):
    launch = compile_sim(top,sources,work,params=params,backend=config().get('interactive','iverilog'))
    return subprocess.Popen(launch, cwd=work, stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)


def protected_probe(root, source, tb):
    # This fixture deliberately tests two distinct backends, not vendor encryption.
    plain = compile_sim('probe',[tb,source],root,backend='iverilog')
    run([tool('verilator'),'--cc','--protect-lib','source','--top-module','source','--Mdir','protected',source],root,root/'protect.log')
    run([tool('make'),'-C','protected','-f','Vsource.mk','-j2','libsource.a'],root,root/'lib.log')
    run([tool('verilator'),'--binary','--timing','-j','2','--top-module','probe','--Mdir','linked',
         tb,'protected/source.sv',root/'protected/libsource.a'],root,root/'link.log')
    return plain, ['linked/Vprobe']


def topology(workspace, top, response, output):
    script = (f'read_slang --keep-hierarchy --top {top} -f {response}; '
              f'hierarchy -check -top {top}; proc; write_json {output}')
    run([tool('yosys'),'-Q','-T','-m','slang','-p',script], workspace)


def synthesize(work, top, params, name):
    cfg = config()
    backend = cfg.get('synthesis','yosys')
    log = work / f'{name}-synth.log'
    if backend == 'dc':
        # The site Tcl owns libraries, constraints and report extraction.
        script = Path(cfg.get('dc_script','')).resolve()
        if not script.is_file():
            raise ValueError('dc requires a project dc_script')
        output = work / f'{name}.metrics.json'
        if output.exists():
            raise ValueError('use a fresh DC output directory')
        env = dict(os.environ, UARCH_TOP=top, UARCH_PARAMS=json.dumps(params),
                   UARCH_METRICS=str(output.resolve()), UARCH_VARIANT=name)
        with log.open('w') as stream:
            subprocess.run([tool('dc'),'-f',script], cwd=work,env=env,stdout=stream,
                           stderr=subprocess.STDOUT,check=True)
        metrics = json.loads(output.read_text())
        if not isinstance(metrics,dict) or not metrics:
            raise ValueError('DC script must produce nonempty metrics')
        return {'backend':'dc','measurements':metrics}
    if backend != 'yosys':
        raise ValueError(f'unknown synthesis backend: {backend}')
    if envelope(work / f'{top}.sv'):
        raise ValueError('Yosys synthesis requires unprotected RTL')
    netlist = work / f'{name}.json'
    settings = ' '.join(f'-set {k} {v}' for k,v in params.items())
    script = (f'read_verilog -sv {top}.sv; chparam {settings} {top}; '
              f'synth -top {top}; check -assert; ltp -noff; write_json {netlist.name}')
    text = run([tool('yosys'),'-Q','-T','-p',script],work,log)
    cells = json.loads(netlist.read_text())['modules'][top]['cells']
    match = re.search(r'Longest topological path .*\(length=(\d+)\)',text)
    if not match:
        raise ValueError(f'missing topological depth in {log}')
    return {'generic_cells':len(cells),'flops':sum('DFF' in c['type'] for c in cells.values()),
            'path_depth':int(match[1])}


def site_flow(args):
    """Run an existing Tcl or a site-owned driver as-is; do not infer signoff."""
    cfg = config()
    if args.flow == 'dc' and (args.script or cfg.get('dc_script')):
        script = Path(args.script or cfg['dc_script']).resolve(strict=True)
        if not script.is_file():
            raise ValueError('DC requires a Tcl file')
        argv = [tool('dc'), '-f', str(script)]
    else:
        if args.script:
            raise ValueError('--script is only for dc; configure site commands in flows')
        flows = cfg.get('flows', {})
        argv = flows.get(args.flow) if isinstance(flows,dict) else None
        if not isinstance(argv,list) or not argv or not all(isinstance(x,str) and x for x in argv):
            raise ValueError(f'configure flows.{args.flow} as an argv list')
    source = args.source.resolve(strict=True)
    if not source.is_dir():
        raise ValueError('expected a source directory')
    work = args.work.resolve()
    argv = [arg.replace('{work}',str(source)).replace('{out}',str(work)) for arg in argv]
    if args.dry_run:
        return {'argv':argv,'cwd':str(work),'source':str(source)}
    work.mkdir(parents=True,exist_ok=False)
    log = work/'flow.log'
    with log.open('w') as stream:
        proc = subprocess.run(argv, cwd=work, stdout=stream, stderr=subprocess.STDOUT,
                              env=dict(os.environ,UARCH_SOURCE=str(source),UARCH_OUTPUT=str(work)))
    if proc.returncode:
        raise ValueError(f'{args.flow} exited {proc.returncode}; see {log}')
    return {'status':'executed','log':str(log),'cwd':str(work)}


def add_commands(commands):
    eda = commands.add_parser('eda').add_subparsers(dest='action',required=True)
    eda.add_parser('doctor')
    flow = eda.add_parser('flow',help='invoke existing DC Tcl or a site-owned argv command')
    flow.add_argument('flow')
    flow.add_argument('--script',type=Path)
    flow.add_argument('--source',type=Path,required=True)
    flow.add_argument('--work',type=Path,required=True)
    flow.add_argument('--dry-run',action='store_true')
    sim = eda.add_parser('simulate')
    sim.add_argument('--top',required=True)
    sim.add_argument('--backend',choices=['iverilog','verilator','vcs','uvs'])
    sim.add_argument('--work',type=Path,required=True)
    sim.add_argument('--dry-run',action='store_true')
    sim.add_argument('--plusarg', action='append',default=[])
    sim.add_argument('sources',type=Path,nargs='+')


def cli(args):
    if args.action == 'flow':
        return site_flow(args)
    if args.action == 'doctor':
        return {k:shutil.which(tool(k)) for k in ('vcs','uvs','dc','verilator','iverilog','vvp','yosys','make')}
    plan = sim_plan(args.top,args.sources,args.work,backend=args.backend)
    plan['launch'].extend(args.plusarg)
    if args.dry_run:
        return plan
    args.work.mkdir(parents=True,exist_ok=False)
    run(plan['build'],args.work,args.work/'build.log')
    run(plan['launch'],args.work,args.work/'sim.log')
    return {'status':'executed','backend':plan['backend'],'cwd':plan['cwd'],'formats':plan['formats']}
