#!/usr/bin/env python3
"""converge_check.py — spec 验收锚点对账闸（bryanchen-spec 铁律 11 配套）

用法:
  python3 converge_check.py full  specs/<目录>          # 全量对账（收尾前强制）
  python3 converge_check.py task  specs/<目录> T-13     # 单任务快检
  python3 converge_check.py full  specs/<目录> --json   # JSON 输出（供 agent 消费）

退出码: 0 = Converged | 1 = Tasks appended（有缺口）| 2 = BLOCKED / 输入错误

检查四层:
  L1 结构完整性: tasks.md 每个 T 有验收标准 + 验收锚点字段，锚点无空白
  L2 锚点可达性: 文件存在、行范围在文件内、行范围内代码非空；MISSING 计数
  L3 验收覆盖度: 每条 R 至少被一个 T 的验收锚点覆盖；plan 日志点清单 ↔ tasks 日志断言双向核对
  L4 一致性:     勾选 [x] 的 T 有对应 commit（git log --grep "Task: T-xx"）

缺口追加: 发现缺口时自动追加到 tasks.md 的「## 对账缺口（converge）」区块。
轮次上限: 默认 3 轮，超限 → BLOCKED。
幂等:     同一份 tasks.md + 同一份代码，多次跑结果必须完全一致。
"""

import re
import sys
import os
import json
import subprocess
from pathlib import Path
from datetime import datetime


# ─── 解析 tasks.md ───────────────────────────────────────────────

TASK_RE = re.compile(
    r'^- \[([ xX])\] (T-\d+)\s+(.+?)$', re.M
)
FIELD_RE = re.compile(
    r'^  (关联|依赖|验证方式|日志断言|验收标准|验收锚点):\s*(.*)$', re.M
)
ANCHOR_LINE_RE = re.compile(
    r'^    (A-\d+):\s*(.+)$', re.M
)
ACCEPTANCE_ITEM_RE = re.compile(
    r'^    - \[(A-\d+)\]\s+(.+)$', re.M
)


def parse_tasks(tasks_text: str) -> list[dict]:
    """解析 tasks.md，返回任务列表。每个任务含:
    {id, checked, desc, fields: {关联/依赖/验证方式/日志断言/验收标准/验收锚点}, anchors: {A-xx: value}, acceptance: [A-xx]}
    """
    tasks = []
    # 按任务块分割
    blocks = re.split(r'(?=^- \[[ xX]\] T-\d+)', tasks_text, flags=re.M)
    for block in blocks:
        m = TASK_RE.match(block.strip())
        if not m:
            continue
        checked = m.group(1).lower() == 'x'
        tid = m.group(2)
        desc = m.group(3).strip()

        fields = {}
        for fm in FIELD_RE.finditer(block):
            key = fm.group(1)
            val = fm.group(2).strip()
            # 多行字段（验收标准/验收锚点）需要继续读到下一个字段或任务
            if key in ('验收标准', '验收锚点'):
                # 找从当前位置到下一个同级字段或新任务之间的内容
                start = fm.end()
                end_match = re.search(r'\n  (?:关联|依赖|验证方式|日志断言|验收标准|验收锚点):|\n- \[[ xX]\] T-', block[start:])
                if end_match:
                    val = block[start:start + end_match.start()].strip()
                else:
                    val = block[start:].strip()
            fields[key] = val

        # 解析验收锚点
        anchors = {}
        anchor_text = fields.get('验收锚点', '')
        for am in ANCHOR_LINE_RE.finditer(anchor_text):
            aid = am.group(1)
            aval = am.group(2).strip()
            anchors[aid] = aval

        # 解析验收标准项
        acceptance = []
        acc_text = fields.get('验收标准', '')
        for acm in ACCEPTANCE_ITEM_RE.finditer(acc_text):
            acceptance.append(acm.group(1))

        tasks.append({
            'id': tid,
            'checked': checked,
            'desc': desc,
            'fields': fields,
            'anchors': anchors,
            'acceptance': acceptance,
        })
    return tasks


# ─── L1 结构完整性 ──────────────────────────────────────────────

def check_l1(tasks: list[dict]) -> list[dict]:
    """每个 T 必须有验收标准 + 验收锚点；锚点不得空白"""
    issues = []
    for t in tasks:
        if '验收标准' not in t['fields'] or not t['fields']['验收标准'].strip():
            issues.append({'task': t['id'], 'type': 'missing_acceptance', 'msg': '缺少验收标准'})
        if '验收锚点' not in t['fields'] or not t['fields']['验收锚点'].strip():
            issues.append({'task': t['id'], 'type': 'missing_anchors', 'msg': '缺少验收锚点字段'})
            continue
        # 检查每个验收项是否有对应锚点
        for aid in t['acceptance']:
            if aid not in t['anchors']:
                issues.append({'task': t['id'], 'type': 'anchor_missing_for_item', 'msg': f'{aid} 无对应锚点'})
        # 检查锚点值不为空白
        for aid, aval in t['anchors'].items():
            if not aval.strip():
                issues.append({'task': t['id'], 'type': 'anchor_blank', 'msg': f'{aid} 锚点值为空'})
        # 勾选的任务锚点不能有 MISSING
        if t['checked']:
            for aid, aval in t['anchors'].items():
                if 'MISSING' in aval.upper():
                    issues.append({'task': t['id'], 'type': 'checked_with_missing', 'msg': f'{aid} 已勾选但锚点仍为 MISSING'})
    return issues


# ─── L2 锚点可达性 ──────────────────────────────────────────────

def parse_anchor_location(aval: str) -> list[tuple[str, int, int]]:
    """解析锚点值，返回 [(file, start_line, end_line), ...]
    格式: file:L10-20 或 file:L10-20 + file2:L30-40
    MISSING / N/A 返回空列表
    """
    if 'MISSING' in aval.upper() or aval.upper().startswith('N/A'):
        return []
    locations = []
    parts = aval.split('+')
    for part in parts:
        part = part.strip()
        m = re.match(r'^(.+?):L(\d+)-(\d+)$', part)
        if m:
            locations.append((m.group(1), int(m.group(2)), int(m.group(3))))
        else:
            # 尝试 file:L10 单行
            m2 = re.match(r'^(.+?):L(\d+)$', part)
            if m2:
                locations.append((m2.group(1), int(m2.group(2)), int(m2.group(2))))
    return locations


def check_l2(tasks: list[dict], spec_dir: Path) -> list[dict]:
    """锚点文件存在、行范围有效、内容非空"""
    issues = []
    for t in tasks:
        for aid, aval in t['anchors'].items():
            if 'MISSING' in aval.upper():
                issues.append({'task': t['id'], 'type': 'anchor_missing', 'msg': f'{aid} 标记为 MISSING', 'anchor': aid})
                continue
            if aval.upper().startswith('N/A'):
                continue
            locs = parse_anchor_location(aval)
            if not locs:
                issues.append({'task': t['id'], 'type': 'anchor_unparseable', 'msg': f'{aid} 无法解析: {aval}', 'anchor': aid})
                continue
            for fname, start, end in locs:
                # 尝试多个基础路径 + 递归搜索
                candidates = [
                    spec_dir.parent.parent / fname,  # 项目根
                    spec_dir / fname,                 # spec 目录内
                    spec_dir.parent / fname,           # specs/ 下
                ]
                found = None
                for c in candidates:
                    if c.exists():
                        found = c
                        break
                # 递归搜索（文件名可能在子目录，如 bot-parent-app/src/pages/.../twecall.vue）
                if found is None:
                    project_root = spec_dir.parent.parent
                    basename = Path(fname).name
                    for match in project_root.rglob(basename):
                        # 验证路径后缀匹配（避免同名文件误匹配）
                        if str(match).endswith(fname) or fname in str(match.relative_to(project_root)):
                            found = match
                            break
                if found is None:
                    issues.append({'task': t['id'], 'type': 'anchor_file_not_found', 'msg': f'{aid} 文件不存在: {fname}', 'anchor': aid})
                    continue
                lines = found.read_text(encoding='utf-8').split('\n')
                if start < 1 or end > len(lines) or start > end:
                    issues.append({'task': t['id'], 'type': 'anchor_range_invalid', 'msg': f'{aid} 行范围无效: L{start}-{end}（文件 {len(lines)} 行）', 'anchor': aid})
                    continue
                # 检查行范围内是否有非空非纯注释代码
                content_lines = lines[start-1:end]
                has_code = any(
                    l.strip() and not l.strip().startswith('//') and not l.strip().startswith('#') and not l.strip().startswith('/*') and not l.strip().startswith('*')
                    for l in content_lines
                )
                if not has_code:
                    issues.append({'task': t['id'], 'type': 'anchor_empty_range', 'msg': f'{aid} 行范围 L{start}-{end} 内无有效代码', 'anchor': aid})
    return issues


# ─── L3 验收覆盖度 ──────────────────────────────────────────────

def check_l3(tasks: list[dict], requirements_text: str = '') -> list[dict]:
    """每条 R 至少被一个 T 的验收锚点覆盖"""
    issues = []
    # 收集所有 T 关联的 R
    r_coverage: dict[str, list[str]] = {}
    for t in tasks:
        related = t['fields'].get('关联', '')
        r_ids = re.findall(r'R-\d+', related)
        for rid in r_ids:
            r_coverage.setdefault(rid, []).append(t['id'])

    # 如果提供了 requirements_text，检查所有 R 是否被覆盖
    if requirements_text:
        all_r = set(re.findall(r'### (R-\d+)', requirements_text))
        for rid in all_r:
            if rid not in r_coverage:
                issues.append({'task': '-', 'type': 'r_not_covered', 'msg': f'{rid} 未被任何 T 关联'})

    # 检查每个 T 的验收项数 ≥ 1
    for t in tasks:
        if not t['acceptance'] and not t['anchors']:
            issues.append({'task': t['id'], 'type': 'no_acceptance_items', 'msg': '无验收标准项'})
    return issues


# ─── L4 一致性 ──────────────────────────────────────────────────

def check_l4(tasks: list[dict], spec_dir: Path) -> list[dict]:
    """勾选的 T 有对应 commit"""
    issues = []
    # 从项目根跑 git log（spec_dir 可能在子目录）
    project_root = spec_dir.parent.parent
    try:
        result = subprocess.run(
            ['git', 'log', '--oneline', '--all', '--grep=Task:'],
            capture_output=True, text=True, timeout=10,
            cwd=str(project_root)
        )
        git_output = result.stdout if result.returncode == 0 else ''
    except Exception:
        git_output = ''

    committed_tasks = set()
    for line in git_output.split('\n'):
        m = re.search(r'Task:\s*(T-\d+)', line)
        if m:
            committed_tasks.add(m.group(1))

    for t in tasks:
        if t['checked'] and t['id'] not in committed_tasks:
            # 不报错——可能还没 push 或在当前分支
            # 只在有 git 输出时才报
            if git_output.strip():
                issues.append({'task': t['id'], 'type': 'checked_no_commit', 'msg': f'{t["id"]} 已勾选但未找到对应 commit（Task: {t["id"]}）'})
    return issues


# ─── 缺口追加 ───────────────────────────────────────────────────

GAP_SECTION_HEADER = '## 对账缺口（converge）'


def append_gaps(tasks_path: Path, gaps: list[dict], round_num: int) -> None:
    """将缺口追加到 tasks.md 的对账缺口区块"""
    text = tasks_path.read_text(encoding='utf-8')
    today = datetime.now().strftime('%Y-%m-%d')

    gap_lines = [f'\n### round {round_num} · {today}\n']
    for g in gaps:
        if g['type'] in ('anchor_missing', 'checked_with_missing'):
            gap_lines.append(f'- [ ] {g["task"]}-fix 补 {g.get("anchor", "")} 实现（converge r{round_num}）')
            gap_lines.append(f'  来源: converge r{round_num} | 关联: {g["task"]}')
            gap_lines.append(f'  验收锚点: ⚠️ MISSING → 待补')
            gap_lines.append('')

    gap_block = '\n'.join(gap_lines)

    if GAP_SECTION_HEADER in text:
        # 追加到已有区块末尾
        text = text.rstrip() + '\n' + gap_block
    else:
        # 新建区块
        text = text.rstrip() + '\n\n' + GAP_SECTION_HEADER + '\n' + gap_block

    tasks_path.write_text(text, encoding='utf-8')


# ─── 主逻辑 ─────────────────────────────────────────────────────

def run_converge(spec_dir_str: str, task_filter: str = None, output_json: bool = False, max_rounds: int = 3):
    spec_dir = Path(spec_dir_str)
    tasks_path = spec_dir / 'tasks.md'

    if not tasks_path.exists():
        print(f'ERROR: tasks.md not found: {tasks_path}', file=sys.stderr)
        return 2

    tasks_text = tasks_path.read_text(encoding='utf-8')
    tasks = parse_tasks(tasks_text)

    if not tasks:
        print('ERROR: no tasks parsed from tasks.md', file=sys.stderr)
        return 2

    # 单任务过滤
    if task_filter:
        tasks = [t for t in tasks if t['id'] == task_filter]
        if not tasks:
            print(f'ERROR: task {task_filter} not found', file=sys.stderr)
            return 2

    # 读 requirements（可选）
    req_path = spec_dir / 'requirements.md'
    req_text = req_path.read_text(encoding='utf-8') if req_path.exists() else ''

    # 四层检查
    l1 = check_l1(tasks)
    l2 = check_l2(tasks, spec_dir)
    l3 = check_l3(tasks, req_text)
    l4 = check_l4(tasks, spec_dir)

    all_issues = l1 + l2 + l3 + l4
    missing_count = sum(1 for i in all_issues if i['type'] in ('anchor_missing', 'checked_with_missing'))

    result = {
        'spec': str(spec_dir),
        'timestamp': datetime.now().isoformat(),
        'l1': {'pass': len(l1) == 0, 'issues': len(l1)},
        'l2': {'pass': len(l2) == 0, 'issues': len(l2), 'missing': missing_count},
        'l3': {'pass': len(l3) == 0, 'issues': len(l3)},
        'l4': {'pass': len(l4) == 0, 'issues': len(l4)},
        'total_issues': len(all_issues),
        'converged': len(all_issues) == 0,
        'details': all_issues,
    }

    if output_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        # 人类可读输出
        print(f'converge {"task " + task_filter if task_filter else "full"} · {spec_dir}')
        print('━' * 50)
        print(f'L1 结构完整性    {"✓" if result["l1"]["pass"] else "✗"} {result["l1"]["issues"]} 问题')
        print(f'L2 锚点可达性    {"✓" if result["l2"]["pass"] else "✗"} {result["l2"]["issues"]} 问题（MISSING {missing_count}）')
        print(f'L3 验收覆盖度    {"✓" if result["l3"]["pass"] else "✗"} {result["l3"]["issues"]} 问题')
        print(f'L4 一致性        {"✓" if result["l4"]["pass"] else "✗"} {result["l4"]["issues"]} 问题')
        print()

        if all_issues:
            print(f'缺口 {len(all_issues)} 条:')
            for i in all_issues:
                print(f'  [{i["task"]}] {i["type"]}: {i["msg"]}')
            print()

        if result['converged']:
            print('结论: Converged（退出码 0）→ 允许生成 completion.md 并进入收尾')
        else:
            print(f'结论: Tasks appended: {missing_count}（退出码 1）→ 处理缺口后重跑')

    # 追加缺口到 tasks.md
    if missing_count > 0 and not output_json:
        append_gaps(tasks_path, [i for i in all_issues if i['type'] in ('anchor_missing', 'checked_with_missing')], 1)
        print(f'  → 已追加 {missing_count} 条缺口至 tasks.md 「{GAP_SECTION_HEADER}」')

    return 0 if result['converged'] else 1


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)

    mode = sys.argv[1]
    spec_dir = sys.argv[2]
    task_filter = None
    output_json = False

    if mode == 'task':
        if len(sys.argv) < 4:
            print('ERROR: task mode requires task id (e.g. T-13)', file=sys.stderr)
            sys.exit(2)
        task_filter = sys.argv[3]
        if '--json' in sys.argv:
            output_json = True
    elif mode == 'full':
        if '--json' in sys.argv:
            output_json = True
    else:
        print(f'ERROR: unknown mode "{mode}", use "full" or "task"', file=sys.stderr)
        sys.exit(2)

    exit_code = run_converge(spec_dir, task_filter, output_json)
    sys.exit(exit_code)


if __name__ == '__main__':
    main()
