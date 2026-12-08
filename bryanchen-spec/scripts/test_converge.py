#!/usr/bin/env python3
"""test_converge.py — converge_check.py 回归测试（零依赖，stdlib only）

用法: python3 test_converge.py            # 全跑，0=全绿
      python3 test_converge.py -v        # 打印每个用例的命令与输出

覆盖：解析兼容性（4 空格/2 空格/行内/日志断言/N/A）、真缺陷拦截（MISSING/行号越界/
文件不存在/R 未覆盖/勾选无 commit）、幂等与轮次上限（3 轮后 BLOCKED）、--json 不改写、
task 单任务模式。
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / 'converge_check.py'
VERBOSE = '-v' in sys.argv

PASSED = []


def run(args, cwd):
    """跑 converge，返回 (退出码, stdout+stderr)"""
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)] + args,
        cwd=str(cwd), capture_output=True, text=True,
    )
    out = proc.stdout + proc.stderr
    if VERBOSE:
        print(f'    $ converge {" ".join(args)}\n    → 退出码 {proc.returncode}')
        for line in out.strip().split('\n'):
            print(f'      {line}')
    return proc.returncode, out


def make_spec(root, name, tasks, requirements=''):
    """造一个 specs/<name>/ 目录（tasks.md + requirements.md）"""
    d = root / 'specs' / name
    d.mkdir(parents=True)
    (d / 'tasks.md').write_text(tasks, encoding='utf-8')
    (d / 'requirements.md').write_text(
        requirements or '> 版本: v0.1.0\n\n## 需求条款\n\n### R-01 登录\n### R-02 锁定\n',
        encoding='utf-8',
    )
    return d


def code_file(root):
    """给锚点准备一个真实代码文件（6 行，L5-6 有实现）"""
    src = root / 'src'
    src.mkdir(exist_ok=True)
    (src / 'auth.py').write_text(
        'def login():\n    pass\n\ndef verify():\n    return 401\n', encoding='utf-8')
    return src


def ok_tasks(anchor='src/auth.py:L5-6', indent='    '):
    """标准两条任务，全部合格"""
    return (
        '- [x] T-01 实现短信登录\n'
        '  关联: R-01\n'
        '  依赖: 无\n'
        '  验证方式: 单测\n'
        '  验收标准:\n'
        f'{indent}- [A-01] 错误码 401\n'
        '  验收锚点:\n'
        f'{indent}A-01: {anchor}\n'
        '\n'
        '- [ ] T-02 失败锁定\n'
        '  关联: R-02\n'
        '  依赖: T-01\n'
        '  验证方式: 人工\n'
        '  验收标准:\n'
        f'{indent}- [A-01] 5 次锁定\n'
        '  验收锚点:\n'
        '    A-01: src/auth.py:L1-2\n'
    )


def assert_eq(actual, expected, what):
    assert actual == expected, f'{what}: 期望 {expected!r}，实际 {actual!r}'


def assert_in(needle, haystack, what):
    assert needle in haystack, f'{what}: 输出里找不到 {needle!r}'


def gap_count(tasks_md_text):
    """tasks.md 里已登记的缺口条目数（标题行 + 来源行各 1 次 = 2/条，除以 2）"""
    return tasks_md_text.count('  来源: converge r')


# ─── 用例 ────────────────────────────────────────────────────────

def case_template():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        make_spec(root, 's', ok_tasks())
        code, out = run(['full', 'specs/s'], root)
        assert_eq(code, 0, '模板写法应放行')
        assert_in('Converged', out, '输出')
        assert_in('> converge: Converged @', out, '报告行')


def case_two_space_indent():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        make_spec(root, 's', ok_tasks(indent='  '))
        code, _ = run(['full', 'specs/s'], root)
        assert_eq(code, 0, '2 空格缩进应放行')


def case_inline():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        make_spec(root, 's', (
            '- [x] T-01 实现\n'
            '  关联: R-01\n'
            '  依赖: 无\n'
            '  验证方式: 单测\n'
            '  验收标准: - [A-01] 错误码 401\n'
            '  验收锚点: A-01: src/auth.py:L5-6\n'
            '\n'
            '- [ ] T-02 锁定\n'
            '  关联: R-02\n'
            '  依赖: T-01\n'
            '  验证方式: 人工\n'
            '  验收标准: - [A-01] 锁定\n'
            '  验收锚点: A-01: src/auth.py:L1-2\n'
        ))
        code, _ = run(['full', 'specs/s'], root)
        assert_eq(code, 0, '行内写法应放行')


def case_logging_field():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        make_spec(root, 's', (
            '- [x] T-01 批处理\n'
            '  关联: R-01\n'
            '  依赖: 无\n'
            '  验证方式: 跑一次批处理\n'
            '  日志断言: 日志须出现「开始 runId=…」与「结束 处理=N」\n'
            '  验收标准:\n'
            '    - [A-01] 有开始与结束日志\n'
            '  验收锚点:\n'
            '    A-01: src/auth.py:L1-2\n'
            '\n'
            '- [ ] T-02 锁定\n'
            '  关联: R-02\n'
            '  依赖: T-01\n'
            '  验证方式: 人工\n'
            '  验收标准:\n'
            '    - [A-01] 锁定\n'
            '  验收锚点:\n'
            '    A-01: src/auth.py:L5-6\n'
        ))
        code, _ = run(['full', 'specs/s'], root)
        assert_eq(code, 0, '日志断言字段不应破坏解析')


def case_na_anchor():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        make_spec(root, 's', (
            '- [x] T-01 纯计算\n'
            '  关联: R-01\n'
            '  依赖: 无\n'
            '  验证方式: 单测\n'
            '  验收标准:\n'
            '    - [A-01] 结果正确\n'
            '  验收锚点:\n'
            '    A-01: N/A(纯计算无文件落点)\n'
        ), requirements='> 版本: v0.1.0\n\n## 需求条款\n\n### R-01 登录\n')
        code, _ = run(['full', 'specs/s'], root)
        assert_eq(code, 0, 'N/A 锚点应放行')


def case_missing_anchor_idempotent():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        spec = make_spec(root, 's', ok_tasks(anchor='⚠️ MISSING'))
        code, out = run(['full', 'specs/s'], root)
        assert_eq(code, 1, 'MISSING 应拦截')
        assert_in('checked_with_missing', out, '输出')
        text1 = (spec / 'tasks.md').read_text(encoding='utf-8')
        assert_eq(gap_count(text1), 1, '同一锚点只记一条缺口（不双计）')
        # 再跑一次：条目不去重追加，轮次推进
        code2, out2 = run(['full', 'specs/s'], root)
        assert_eq(code2, 1, '仍有缺口应继续拦截')
        text2 = (spec / 'tasks.md').read_text(encoding='utf-8')
        assert_eq(gap_count(text2), 1, '重复跑不得重复追加缺口')
        assert_in('round=2', text2, '轮次应推进')


def case_round_limit():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        spec = make_spec(root, 's', ok_tasks(anchor='⚠️ MISSING'))
        codes = [run(['full', 'specs/s'], root)[0] for _ in range(4)]
        assert_eq(codes[:3], [1, 1, 1], '前三轮应可继续修')
        assert_eq(codes[3], 2, '第四轮应 BLOCKED')
        text = (spec / 'tasks.md').read_text(encoding='utf-8')
        assert_in('round=3', text, 'BLOCKED 后不应继续推进轮次')


def case_bad_range():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        spec = make_spec(root, 's', ok_tasks(anchor='src/auth.py:L1-9999'))
        code, out = run(['full', 'specs/s'], root)
        assert_eq(code, 1, '越界行号应拦截')
        assert_in('anchor_range_invalid', out, '输出')
        assert_in('anchor_range_invalid', (spec / 'tasks.md').read_text(encoding='utf-8'), '应落盘')


def case_missing_file():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        spec = make_spec(root, 's', ok_tasks(anchor='src/not_exist.py:L1-5'))
        code, out = run(['full', 'specs/s'], root)
        assert_eq(code, 1, '文件不存在应拦截')
        assert_in('anchor_file_not_found', out, '输出')
        assert_in('anchor_file_not_found', (spec / 'tasks.md').read_text(encoding='utf-8'), '应落盘')


def case_uncovered_requirement():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        spec = make_spec(
            root, 's',
            ok_tasks(),
            requirements='> 版本: v0.1.0\n\n## 需求条款\n\n### R-01 登录\n### R-02 锁定\n### R-03 审计\n',
        )
        code, out = run(['full', 'specs/s'], root)
        assert_eq(code, 1, 'R 未覆盖应拦截')
        assert_in('r_not_covered', out, '输出')
        assert_in('类型: r_not_covered', (spec / 'tasks.md').read_text(encoding='utf-8'), '应落盘')


def case_json_no_write():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        spec = make_spec(root, 's', ok_tasks(anchor='⚠️ MISSING'))
        before = (spec / 'tasks.md').read_text(encoding='utf-8')
        code, out = run(['full', 'specs/s', '--json'], root)
        assert_eq(code, 1, 'JSON 模式退出码不变')
        data = json.loads(out)
        assert_eq(data['unique_gaps'], 1, 'JSON unique_gaps')
        assert_eq((spec / 'tasks.md').read_text(encoding='utf-8'), before, 'JSON 模式不得改写 tasks.md')


def case_task_mode():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        make_spec(root, 's', ok_tasks())
        code, out = run(['task', 'specs/s', 'T-01'], root)
        assert_eq(code, 0, '单任务模式不应因其他 R 未覆盖误报')
        assert_in('Converged', out, '输出')


def case_checked_without_commit():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        spec = make_spec(root, 's', ok_tasks())
        git = ['git', '-c', 'user.email=t@t', '-c', 'user.name=t']
        if subprocess.run(['git', 'init', '-q', str(root)]).returncode != 0:
            return  # 无 git 环境跳过
        subprocess.run(['git', 'add', '-A'], cwd=str(root), check=True)
        subprocess.run(git + ['commit', '-qm', 'chore: init\n\nTask: T-02'],
                       cwd=str(root), check=True)
        code, out = run(['full', 'specs/s'], root)
        assert_eq(code, 1, 'T-01 勾选但无 Task: T-01 的 commit，应拦截')
        assert_in('checked_no_commit', out, '输出')
        assert_in('类型: checked_no_commit', (spec / 'tasks.md').read_text(encoding='utf-8'), '应落盘')


def case_all_checked_committed():
    """勾选的 T 都有 Task: footer 的 commit 时，L4 必须放行（回归 L-27：--oneline 读不到 footer）"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        code_file(root)
        make_spec(root, 's', (
            '- [x] T-01 实现\n'
            '  关联: R-01\n'
            '  依赖: 无\n'
            '  验证方式: 单测\n'
            '  验收标准:\n'
            '    - [A-01] 返回 401\n'
            '  验收锚点:\n'
            '    A-01: src/auth.py:L5-6\n'
        ), requirements='> 版本: v0.1.0\n\n## 需求条款\n\n### R-01 登录\n')
        if subprocess.run(['git', 'init', '-q', str(root)]).returncode != 0:
            return
        subprocess.run(['git', 'add', '-A'], cwd=str(root), check=True)
        subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t',
                        'commit', '-qm', 'feat: T-01\n\nSpec: specs/s\nTask: T-01'],
                       cwd=str(root), check=True)
        code, out = run(['full', 'specs/s'], root)
        assert_eq(code, 0, 'commit 齐全时 L4 应放行（--oneline 读不到 footer 会误报）')
        assert_in('L4 一致性        ✓', out, '输出')


CASES = [
    ('模板标准写法', case_template),
    ('2 空格缩进', case_two_space_indent),
    ('行内写法', case_inline),
    ('日志断言字段', case_logging_field),
    ('N/A 锚点', case_na_anchor),
    ('MISSING 只记一条 + 幂等', case_missing_anchor_idempotent),
    ('3 轮后 BLOCKED', case_round_limit),
    ('行号越界', case_bad_range),
    ('锚点文件不存在', case_missing_file),
    ('R 未覆盖落盘', case_uncovered_requirement),
    ('--json 不改写', case_json_no_write),
    ('单任务模式', case_task_mode),
    ('勾选无 commit', case_checked_without_commit),
    ('勾选且 commit 齐全（L-27 回归）', case_all_checked_committed),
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
        except Exception as exc:  # 脚本自身异常也要报告
            failed += 1
            print(f'   ✗ 异常: {type(exc).__name__}: {exc}')
    print()
    print(f'结果: {len(CASES) - failed}/{len(CASES)} 通过')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
