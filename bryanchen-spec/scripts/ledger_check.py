#!/usr/bin/env python3
"""ledger_check.py — 台账一致性门（bryanchen-spec 铁律 12 配套）

用法:
  python3 ledger_check.py --repo /path/to/project      # 全量对账（默认 cwd）
  python3 ledger_check.py --repo . --json              # JSON 输出（只读，不改任何文件）

退出码: 0 = 台账一致 | 1 = 有缺口（需补账）| 2 = 输入错误/台账缺失

检查五项:
  A 挂载覆盖: 每个 specs/<目录>/（有 requirements.md）必须在本版 MILESTONE 需求表有一行
  B 死行:     MILESTONE 引用的 spec 目录必须存在
  C 计数:     version.md 的「已挂: N 需求」必须等于本版 MILESTONE 需求表行数
  D 挂载一致: spec 内的「挂载: vX.Y.Z」必须与本版 MILESTONE 的版本号一致
  E 状态滞后: 已有 completion.md 且 converge Converged 的 spec，状态不得仍停留在
              未开始/立项中/施工中/进行中

设计口径:
  - 只读：本脚本永不改写任何文件（补账是人/AI 的动作，脚本只负责发现）
  - 事实源优先级：MILESTONE.md 需求表 > version.md 计数 > spec 内「挂载:」行
  - 每项缺口给出「怎么补」的一句话，避免只报错不给动作
"""

import argparse
import json
import re
import sys
from pathlib import Path

CURRENT_RE = re.compile(r'当前版本:\s*v?(\d+\.\d+\.\d+)')
MOUNTED_RE = re.compile(r'已挂:\s*(\d+)\s*需求')
SPEC_ROW_RE = re.compile(r'^\|\s*`?specs/([^`|\s]+)`?\s*\|', re.M)
MOUNT_LINE_RE = re.compile(r'挂载\s*[:：]?\s*v(\d+\.\d+\.\d+)')
COMPLETION_CONVERGED_RE = re.compile(r'converge:\s*Converged')
STALE_WORDS = ('未开始', '立项中', '施工中', '进行中')
DONE_WORDS = ('已合入', '已完成', '已交付', '已发布', '已发版')

ISSUE_TEXT = {
    'spec_unmounted': '需求未挂账：把该 spec 补进本版 MILESTONE 需求表（spec 目录/需求/状态/负责人）',
    'dead_row': '死行：MILESTONE 引用的 spec 目录不存在，删除该行或修正路径',
    'count_mismatch': '计数不一致：改 version.md 的「已挂: N 需求」或补齐 MILESTONE 行',
    'mount_mismatch': '挂载版本不一致：spec 内「挂载:」行与 MILESTONE 所在版本号统一',
    'mount_unrecorded': '挂载未落账：在该 spec 的 changelog.md 补一行「挂载: vX.Y.Z（日期，依据）」',
    'stale_status': '状态滞后：spec 已完成且 converge Converged，MILESTONE 状态列更新为已合入/待合并',
}


def issue(kind, detail):
    return {'type': kind, 'detail': detail, 'hint': ISSUE_TEXT.get(kind, '')}


def read(path):
    try:
        return path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return ''


def parse_versions(repo):
    """返回 (当前版本号, 已挂需求数, {版本号: MILESTONE 路径})"""
    version_md = read(repo / 'specs/_project/version.md')
    current = CURRENT_RE.search(version_md)
    mounted = MOUNTED_RE.search(version_md)
    milestones = {}
    for path in sorted((repo / 'releases').glob('*/MILESTONE.md')):
        milestones[path.parent.name.lstrip('v')] = path
    return (
        current.group(1) if current else None,
        int(mounted.group(1)) if mounted else None,
        milestones,
    )


def spec_dirs(repo):
    """specs/ 下含 requirements.md 的目录"""
    out = []
    for d in sorted((repo / 'specs').iterdir()) if (repo / 'specs').is_dir() else []:
        if d.is_dir() and (d / 'requirements.md').exists():
            out.append(d.name)
    return out


def milestone_rows(text):
    """需求表行：{spec 名: 状态列文本}"""
    rows = {}
    for m in SPEC_ROW_RE.finditer(text):
        name = m.group(1).rstrip('/')
        line = text[m.start():text.find('\n', m.start())]
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        # 状态列：取第 3 列（spec 目录 | 需求 | 状态 | 负责人）
        status = cells[2] if len(cells) >= 3 else ''
        rows[name] = status
    return rows


def check(repo):
    issues = []
    current, mounted_count, milestones = parse_versions(repo)
    if current is None:
        return [issue('count_mismatch', 'version.md 读不到「当前版本: vX.Y.Z」')], 2
    if current not in milestones:
        return [issue('dead_row', f'找不到 releases/v{current}/MILESTONE.md')], 2

    ms_path = milestones[current]
    rows = milestone_rows(read(ms_path))
    specs = spec_dirs(repo)

    # A 挂载覆盖
    for name in specs:
        if name not in rows:
            issues.append(issue('spec_unmounted', f'specs/{name} 不在 releases/v{current} 需求表'))

    # B 死行
    for name in rows:
        if name not in specs:
            issues.append(issue('dead_row', f'MILESTONE 行 specs/{name} 无对应目录'))

    # C 计数
    if mounted_count is not None and mounted_count != len(rows):
        issues.append(issue(
            'count_mismatch',
            f'version.md 已挂 {mounted_count} 需求，MILESTONE 实际 {len(rows)} 行',
        ))

    # D/E 逐 spec
    for name in specs:
        d = repo / 'specs' / name
        mount = None
        for fname in ('changelog.md', 'completion.md', 'requirements.md', 'plan.md', 'tasks.md'):
            m = MOUNT_LINE_RE.search(read(d / fname))
            if m:
                mount = m.group(1)
                break
        if mount is None:
            issues.append(issue('mount_unrecorded', f'specs/{name} 无「挂载: vX.Y.Z」行'))
        elif name in rows and mount != current:
            issues.append(issue(
                'mount_mismatch',
                f'specs/{name} 挂载 v{mount}，但列出它的 MILESTONE 是 v{current}',
            ))

        completion = d / 'completion.md'
        if completion.exists() and COMPLETION_CONVERGED_RE.search(read(completion)):
            status = rows.get(name, '')
            if status and any(w in status for w in STALE_WORDS) and not any(w in status for w in DONE_WORDS):
                issues.append(issue(
                    'stale_status',
                    f'specs/{name} 已 Converged，MILESTONE 状态仍是「{status}」',
                ))

    return issues, 0


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument('--repo', default='.', help='项目根（含 specs/ 与 releases/）')
    ap.add_argument('--json', action='store_true', help='JSON 输出（只读）')
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    for need in ('specs/_project/version.md', 'releases'):
        if not (repo / need).exists():
            print(f'ERROR: {repo} 下找不到 {need}（未接入台账？先跑 spec init）', file=sys.stderr)
            return 2

    issues, fatal = check(repo)
    if fatal:
        for i in issues:
            print(f'[{i["type"]}] {i["detail"]}', file=sys.stderr)
        return 2

    result = {'repo': str(repo), 'issues': issues, 'converged': not issues}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f'ledger · {repo}')
        print('━' * 50)
        if not issues:
            print('结论: 一致性 ✓（退出码 0）→ 台账无缺口，可继续')
        else:
            print(f'缺口 {len(issues)} 条（退出码 1）:')
            for i in issues:
                print(f'  [{i["type"]}] {i["detail"]}')
                print(f'      → {i["hint"]}')
            print()
            print('结论: 有缺口（退出码 1）→ 按提示补账后重跑；补齐前不得合并/发版')
    return 0 if not issues else 1


if __name__ == '__main__':
    sys.exit(main())
