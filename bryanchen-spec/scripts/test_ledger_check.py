#!/usr/bin/env python3
"""test_ledger_check.py — ledger_check.py 回归测试（零依赖）

用法: python3 test_ledger_check.py [-v]
覆盖：一致放行 / 漏挂 / 死行 / 计数不符 / 挂载版本不一致 / 挂载未落账 /
      状态滞后 / JSON 只读 / 未接入台账。
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / 'ledger_check.py'
VERBOSE = '-v' in sys.argv


def run(repo):
    proc = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(repo)],
                          capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    if VERBOSE:
        print(f'    → 退出码 {proc.returncode}\n' + '\n'.join(f'      {l}' for l in out.strip().split('\n')))
    return proc.returncode, out


def version_md(count=2):
    return ('# 版本台账\n\n'
            f'当前版本: v1.0.0 | 状态: 在途 | 已挂: {count} 需求 / 1 缺陷\n'
            '最近已发: 无\n')


def milestone_md(rows):
    body = '\n'.join(f'| `specs/{name}` | 需求 {name} | {status} | 陈卓 |' for name, status in rows)
    return ('# 里程碑 v1.0.0\n\n## 纳入需求\n\n'
            '| spec 目录 | 需求 | 状态 | 负责人 |\n|---|---|---|---|\n' + body + '\n')


def make_repo(root, *, count=2, rows=None, specs=None, versions=None,
              completion=(False, False), stale=False):
    """造一个最小台账工程"""
    specs = specs if specs is not None else ['a', 'b']
    rows = rows if rows is not None else [(n, '已合入 1.0.0') for n in specs]
    versions = versions or {}
    (root / 'specs/_project').mkdir(parents=True)
    (root / 'releases/v1.0.0').mkdir(parents=True)
    (root / 'specs/_project/version.md').write_text(version_md(count), encoding='utf-8')
    (root / 'releases/v1.0.0/MILESTONE.md').write_text(milestone_md(rows), encoding='utf-8')
    for name in specs:
        d = root / 'specs' / name
        d.mkdir()
        (d / 'requirements.md').write_text('> 版本: v1.0.0\n\n### R-01 x\n', encoding='utf-8')
        ver = versions.get(name, '1.0.0')
        mount = f'- 挂载: v{ver}（2026-12-08，启动确认）\n' if ver else '- 未记挂载\n'
        (d / 'changelog.md').write_text('# 变更记录\n' + mount, encoding='utf-8')
        if completion[0]:
            extra = '> converge: Converged @ 2026-12-08 11:00 | 轮次: 1 | 缺口累计: 0\n' if completion[1] else ''
            (d / 'completion.md').write_text('# 完成清单\n' + extra, encoding='utf-8')
    if stale:
        ms = (root / 'releases/v1.0.0/MILESTONE.md').read_text(encoding='utf-8')
        ms = ms.replace('| 已合入 1.0.0 |', '| 施工中 |', 1)
        (root / 'releases/v1.0.0/MILESTONE.md').write_text(ms, encoding='utf-8')
    return root


def case_ok():
    with tempfile.TemporaryDirectory() as td:
        code, out = run(make_repo(Path(td)))
        assert code == 0, f'一致台账应放行，实际 {code}: {out}'
        assert '一致性 ✓' in out


def case_unmounted():
    with tempfile.TemporaryDirectory() as td:
        root = make_repo(Path(td))
        (root / 'specs/c').mkdir()
        (root / 'specs/c/requirements.md').write_text('### R-01 x\n', encoding='utf-8')
        (root / 'specs/c/changelog.md').write_text('- 挂载: v1.0.0\n', encoding='utf-8')
        code, out = run(root)
        assert code == 1
        assert 'spec_unmounted' in out and 'specs/c' in out


def case_dead_row():
    with tempfile.TemporaryDirectory() as td:
        root = make_repo(Path(td), specs=['a'], rows=[('a', '已合入'), ('gone', '已合入')])
        code, out = run(root)
        assert code == 1
        assert 'dead_row' in out and 'specs/gone' in out


def case_count_mismatch():
    with tempfile.TemporaryDirectory() as td:
        code, out = run(make_repo(Path(td), rows=[('a', '已合入'), ('b', '已合入'), ('c', '已合入')],
                                  specs=['a', 'b', 'c'], count=2))
        assert code == 1
        assert 'count_mismatch' in out


def case_mount_mismatch():
    with tempfile.TemporaryDirectory() as td:
        code, out = run(make_repo(Path(td), versions={'a': '0.9.0'}))
        assert code == 1
        assert 'mount_mismatch' in out


def case_mount_unrecorded():
    with tempfile.TemporaryDirectory() as td:
        code, out = run(make_repo(Path(td), versions={'a': None}))
        assert code == 1
        assert 'mount_unrecorded' in out


def case_stale_status():
    with tempfile.TemporaryDirectory() as td:
        code, out = run(make_repo(Path(td), completion=(True, True), stale=True))
        assert code == 1
        assert 'stale_status' in out


def case_json_readonly():
    with tempfile.TemporaryDirectory() as td:
        root = make_repo(Path(td), specs=['a'], rows=[('a', '已合入')], count=1)
        before = {p: p.read_bytes() for p in root.rglob('*.md')}
        proc = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(root), '--json'],
                              capture_output=True, text=True)
        data = json.loads(proc.stdout)
        assert data['converged'] is True and data['issues'] == []
        after = {p: p.read_bytes() for p in root.rglob('*.md')}
        assert before == after, 'JSON 模式不得改写任何文件'


def case_no_ledger():
    with tempfile.TemporaryDirectory() as td:
        code, out = run(Path(td))
        assert code == 2
        assert 'ERROR' in out


CASES = [
    ('台账一致', case_ok),
    ('漏挂需求（L-30 场景）', case_unmounted),
    ('死行', case_dead_row),
    ('计数不符', case_count_mismatch),
    ('挂载版本不一致', case_mount_mismatch),
    ('挂载未落账', case_mount_unrecorded),
    ('状态滞后', case_stale_status),
    ('JSON 只读', case_json_readonly),
    ('未接入台账', case_no_ledger),
]


def main():
    failed = 0
    for name, fn in CASES:
        print(f'── {name}')
        try:
            fn()
            print('   ✓ 通过')
        except AssertionError as exc:
            failed += 1
            print(f'   ✗ 失败: {exc}')
        except Exception as exc:
            failed += 1
            print(f'   ✗ 异常: {type(exc).__name__}: {exc}')
    print(f'\n结果: {len(CASES) - failed}/{len(CASES)} 通过')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
