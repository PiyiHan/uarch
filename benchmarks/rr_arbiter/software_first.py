"""Software-first demo: screen candidate policies before a single RTL build."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp

from .model import RoundRobinArbiter
from .replay import replay
from .run import RTL
import uarch_eda as eda


class FixedPriority(RoundRobinArbiter):
    def select(self, valid):
        return (valid & -valid).bit_length()-1 if valid else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contract', type=Path, default=Path('contracts/rr_arbiter.tests.json'))
    args = parser.parse_args()
    Path('.uarch').mkdir(exist_ok=True)
    root = Path(mkdtemp(dir='.uarch', prefix='software-first-')).resolve()
    store = root/'tree'
    def cli(*args):
        return json.loads(subprocess.check_output([sys.executable, 'uarch.py', '--store', store, *args]))
    assets = cli('cases','inspect',args.contract)['assets']
    case = Path(next(item['path'] for item in assets if item['id'] == 'directed'))
    common = root/'common'
    common.mkdir()
    shutil.copy(case, common/'case.jsonl')
    shutil.copy(Path(__file__).with_name('model.py'), common/'model.py')
    cli('tree','init','arbiter','--source',common,'--contract',args.contract,'--level','L0','--intent','N:1 仲裁与反压协议')
    cli('tree','freeze','arbiter')
    for name, policy in [('fixed', FixedPriority), ('rotate', RoundRobinArbiter)]:
        work = Path(cli('tree','fork',name,'--parent','arbiter','--level','L1','--intent',name)['workspace'])
        try:
            result = replay(work/'case.jsonl',3,8,policy,work/'trace.hex')
        except ValueError as error:
            if name != 'fixed' or 'cycle 4:' not in str(error):
                raise
            result = {'rejected':str(error)}
        if name == 'fixed' and 'rejected' not in result:
            raise RuntimeError('negative control unexpectedly passed')
        (work/'policy.json').write_text(json.dumps({'policy':name, **result}))
        print(name,result)
    cli('tree','freeze','rotate')
    work = Path(cli('tree','fork','rtl','--parent','rotate','--level','L2','--intent','复用轮转 RTL，回放入选策略向量')['workspace'])
    for file in RTL.glob('*.sv'):
        shutil.copy(file,work)
    mapping = RTL.parent/'cases/ports.json'
    cli('cases','monitor',mapping,'--output',work/'monitor.svh')
    launch = eda.compile_sim('tb',[work/'tb.sv',work/'rr_arbiter.sv'],root,
                             params={'N':3,'DATA_W':8},defines=['UARCH_CAPTURE'],include_dirs=[work])
    shutil.copy(work/'trace.hex',root/'trace.hex')
    log = eda.run([*launch,'+trace=trace.hex','+variant=0'],root,root/'sim.log')
    if 'MISMATCH' in log or 'PASS cycles=12' not in log:
        raise RuntimeError(f'unexpected simulator result: {log}')
    cli('cases','import',mapping,root/'uarch.csv','--output',work/'imported.jsonl')
    original = [json.loads(line) for line in (work/'case.jsonl').read_text().splitlines()]
    observed = [json.loads(line) for line in (work/'imported.jsonl').read_text().splitlines()]
    if observed != [dict(cycle=r['cycle'],inputs=r['inputs'],observed=r['expected']) for r in original]:
        raise RuntimeError('SV port capture differs from original vectors')
    print('RTL → software', replay(work/'imported.jsonl',3,8))
    cli('topology','extract','rtl','--top','rr_arbiter','rr_arbiter.sv')
    subprocess.run([sys.executable,'render_report.py','--store',store,'--node','rtl','--output',root/'report.html'],check=True)


if __name__ == '__main__':
    main()
