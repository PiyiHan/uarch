"""EDA boundary: simulation, lint, synthesis and netlist extraction.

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
    if not isinstance(cfg.get('flows', {}), dict) or not isinstance(cfg.get('dc_script', ''), str):
        raise ValueError('expected flows object and dc_script path')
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
    return yosys_synth(work, top, [f'{top}.sv'], params, name)


def yosys_synth(work, top, sources, params, name):
    """Always use the open-source proxy, even when the site's synthesis is DC."""
    validate_fast(dict(top=top, sources=sources, params=params))
    if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', name):
        raise ValueError('invalid output name')
    if any(envelope(work/n) for n in sources):
        raise ValueError('Yosys synthesis requires unprotected RTL')
    log = work / f'{name}-synth.log'
    netlist = work / f'{name}.json'
    settings = ' '.join(f'-set {k} {v}' for k,v in params.items())
    change = f'chparam {settings} {top}; ' if params else ''
    script = (f"read_verilog -sv {' '.join(sources)}; {change}"
              f'synth -flatten -top {top}; check -assert; ltp -noff; write_json {netlist.name}')
    text = run([tool('yosys'),'-Q','-T','-p',script],work,log,timeout=120)
    cells = json.loads(netlist.read_text())['modules'][top]['cells']
    match = re.search(r'Longest topological path .*\(length=(\d+)\)',text)
    return {'backend':'yosys','generic_cells':len(cells),'flops':sum('DFF' in c['type'] for c in cells.values()),
            'path_depth':int(match[1]) if match else None}


def validate_fast(recipe):
    if not isinstance(recipe,dict) or set(recipe)-{'top','sources','params','maxima'}:
        raise ValueError('fast_rtl needs top, sources and optional integer params')
    limits = recipe.get('maxima', {})
    if not isinstance(limits,dict) or any(k not in ('generic_cells','flops','path_depth') or type(v) is not int or v < 0 for k,v in limits.items()):
        raise ValueError('fast_rtl maxima must be non-negative integer bounds for generic_cells, flops or path_depth')
    top, sources, params = recipe.get('top'), recipe.get('sources'), recipe.get('params',{})
    if not isinstance(top,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',top):
        raise ValueError('invalid fast_rtl top')
    if not isinstance(params,dict) or any(type(v) is not int or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', k) for k,v in params.items()):
        raise ValueError('expected integer parameters')
    if not isinstance(sources,list) or not sources or any(not isinstance(n,str) or not re.fullmatch(r'[A-Za-z0-9_./-]+',n)
            or Path(n).is_absolute() or '..' in Path(n).parts or n.startswith('-') for n in sources):
        raise ValueError('expected simple relative source names')


def fast_rtl(inputs, out, recipe):
    """Build only explicitly listed files in a fresh directory, never in the snapshot."""
    validate_fast(recipe)
    top = recipe['top']
    sources = recipe['sources']
    params = recipe.get('params', {})
    work = out/'fast-rtl'
    work.mkdir()
    for name in sources:
        src = inputs / name
        if not src.resolve().is_relative_to(inputs.resolve()) or not src.is_file():
            raise ValueError(f'invalid RTL input: {name}')
        dst = work / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src,dst)
    log = work/'proxy-synth.log'
    try:
        metrics = yosys_synth(work,top,sources,params,'proxy')
        log = work/'lint.log'
        run([tool('verilator'),'--lint-only','--top-module',top,
             *(f'-G{k}={v}' for k,v in params.items()), *sources], work, log,timeout=60)
    except ValueError as exc:
        if log.is_file():
            text=log.read_text(errors='replace')
            details='\n'.join(line for line in text.splitlines() if 'ERROR:' in line) or text
            raise ValueError(f'{log.name}: {details[-1600:]}') from exc
        raise
    for key,limit in recipe.get('maxima',{}).items():
        if metrics[key] is None or metrics[key] > limit:
            raise ValueError(f'fast_rtl budget exceeded: {key}={metrics[key]}, maximum={limit}; revise the implementation')
    return {'lint':'passed', 'yosys_version':run([tool('yosys'),'-V'],work,timeout=10).strip(),
            'top':top,'params':params, **metrics}


def flow_command(cfg, name, script=None):
    if name == 'dc' and (script or cfg.get('dc_script')):
        path = Path(script or cfg['dc_script']).resolve()
        if not path.is_file() or not os.access(path, os.R_OK):
            raise ValueError('DC requires a readable Tcl file')
        return [tool('dc'), '-f', str(path)]
    if script:
        raise ValueError('--script is only for dc; configure site commands in flows')
    argv = cfg.get('flows', {}).get(name)
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
        raise ValueError(f'configure flows.{name} as an argv list')
    return argv


def doctor():
    """Local availability only. Never start commercial tools or echo wrapper arguments."""
    cfg = config()
    paths = {k: shutil.which(tool(k)) for k in
             ('vcs', 'uvs', 'dc', 'verilator', 'iverilog', 'vvp', 'yosys', 'make', 'c++', 'dot')}
    flows = {}
    for name in sorted({'spyglass', 'uvs', 'dc'} | cfg.get('flows', {}).keys()):
        if name not in cfg.get('flows', {}) and not (name == 'dc' and cfg.get('dc_script')):
            flows[name] = 'not configured'
            continue
        try:
            exe = flow_command(cfg, name)[0]
            flows[name] = shutil.which(exe) or 'executable missing or not executable'
        except ValueError as exc:
            flows[name] = str(exc)
    slang = False
    if paths['yosys']:
        try:
            help_text = run([paths['yosys'], '-Q', '-T', '-m', 'slang', '-p', 'help read_slang'],
                            Path.cwd(), timeout=10)
            slang = 'No such command' not in help_text and 'read_slang' in help_text
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    backends = dict(simulation=cfg.get('simulation', 'verilator'),
                    interactive=cfg.get('interactive', 'iverilog'), synthesis=cfg.get('synthesis', 'yosys'))
    missing = []
    for role, name in backends.items():
        allowed = ('dc', 'yosys') if role == 'synthesis' else ('uvs', 'vcs', 'verilator', 'iverilog')
        if name not in allowed:
            raise ValueError(f'invalid {role} backend')
        needs = {'iverilog': ['vvp'], 'verilator': ['make', 'c++']}.get(name, [])
        missing.extend(k for k in [name, *needs] if not paths[k])
        if name == 'uvs' and 'uvs' not in cfg.get('tools', {}):
            missing.append('tools.uvs')
        if name == 'dc':
            script = Path(cfg.get('dc_script', ''))
            if not script.is_file() or not os.access(script, os.R_OK):
                missing.append('dc_script')
    return {**paths, 'backends': backends, 'missing_for_backends': sorted(set(missing)),
            'flows': flows, 'slang': slang, 'fast_rtl': bool(paths['yosys'] and paths['verilator']),
            'licenses_checked': False}


def site_flow(args):
    """Run an existing Tcl or a site-owned driver as-is; do not infer signoff."""
    argv = flow_command(config(), args.flow, args.script)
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
    eda.add_parser('doctor', help='check local tools, Slang and site flows without checking out licenses')
    fast = eda.add_parser('fast',help='Yosys generic synthesis and Verilator lint')
    fast.add_argument('--top',required=True)
    fast.add_argument('--work',type=Path,required=True)
    fast.add_argument('sources',nargs='+')
    flow = eda.add_parser('flow',help='invoke site SpyGlass/UVS wrappers, DC Tcl or another named flow')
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
    if args.action == 'fast':
        args.work.mkdir(parents=True,exist_ok=False)
        return fast_rtl(Path.cwd(), args.work, dict(top=args.top,sources=args.sources))
    if args.action == 'flow':
        return site_flow(args)
    if args.action == 'doctor':
        return doctor()
    plan = sim_plan(args.top,args.sources,args.work,backend=args.backend)
    plan['launch'].extend(args.plusarg)
    if args.dry_run:
        return plan
    args.work.mkdir(parents=True,exist_ok=False)
    run(plan['build'],args.work,args.work/'build.log')
    run(plan['launch'],args.work,args.work/'sim.log')
    return {'status':'executed','backend':plan['backend'],'cwd':plan['cwd'],'formats':plan['formats']}
