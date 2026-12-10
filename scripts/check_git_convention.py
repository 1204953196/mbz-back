"""Git 规范校验（AGENTS.md §8：分支命名 + 提交信息）。

CI 与本地共用同一套判定，避免"文档写一套、CI 跑另一套"。

口径：
- 分支：`feat/{domain}-{short-desc}` 或 `fix/{domain}-{short-desc}`，domain 取白名单内的领域
- 提交：`{type}({scope}): {描述}`，type 与 scope 均取白名单，描述非空

用法：
    python -m scripts.check_git_convention --branch feat/sales-lead-capture
    python -m scripts.check_git_convention --commit "feat(sales): 开放聊天接口"
    python -m scripts.check_git_convention --range origin/main..HEAD
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

#: 合法的分支前缀（AGENTS.md §8）
BRANCH_TYPES = ("feat", "fix")

#: 合法的提交信息 type（AGENTS.md §8）
COMMIT_TYPES = ("feat", "fix", "refactor", "test", "docs", "chore", "perf")

#: 合法的领域 / scope 白名单（AGENTS.md §8）
SCOPES = (
    "shared",
    "api",
    "sales",
    "teaching",
    "practice",
    "grading",
    "analytics",
    "frontend",
    "deploy",
)

_BRANCH_RE = re.compile(r"^(?P<type>[a-z]+)/(?P<domain>[a-z0-9]+(?:-[a-z0-9]+)*)$")
_COMMIT_RE = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[a-z0-9-]+)\))?: (?P<desc>.+)$")
_MERGE_PREFIXES = ("Merge ", "Revert ", "Merge branch")


def branch_errors(name: str) -> list[str]:
    """返回分支名违反规范的原因列表；空列表表示通过。"""
    errors: list[str] = []
    name = name.strip()
    if not name:
        return ["分支名为空"]

    matched = _BRANCH_RE.match(name)
    if not matched:
        errors.append(
            f"分支名 {name!r} 不符合格式，"
            "应为 feat/{domain}-{short-desc} 或 fix/{domain}-{short-desc}"
        )
        return errors

    branch_type = matched.group("type")
    if branch_type not in BRANCH_TYPES:
        errors.append(f"分支前缀 {branch_type!r} 非法，只允许 {'/'.join(BRANCH_TYPES)}")

    domain = matched.group("domain")
    head, sep, tail = domain.partition("-")
    if not sep or not tail:
        errors.append(f"分支名 {name!r} 缺少 -{{short-desc}} 部分")
    if head not in SCOPES:
        errors.append(f"分支领域 {head!r} 不在白名单内，应为 {'/'.join(SCOPES)}")
    return errors


def commit_errors(subject: str) -> list[str]:
    """返回提交信息违反规范的原因列表；空列表表示通过。"""
    errors: list[str] = []
    subject = subject.strip()
    if not subject:
        return ["提交信息为空"]

    matched = _COMMIT_RE.match(subject)
    if not matched:
        errors.append(
            f"提交信息 {subject!r} 不符合格式，应为 {{type}}({{scope}}): {{描述}}"
        )
        return errors

    scope = matched.group("scope")
    if not scope:
        errors.append(f"提交信息 {subject!r} 缺少 scope，应写成 {{type}}({{scope}}): {{描述}}")
        return errors

    commit_type = matched.group("type")
    if commit_type not in COMMIT_TYPES:
        errors.append(f"提交 type {commit_type!r} 非法，只允许 {'/'.join(COMMIT_TYPES)}")

    scope = matched.group("scope")
    if scope not in SCOPES:
        errors.append(f"提交 scope {scope!r} 不在白名单内，应为 {'/'.join(SCOPES)}")

    if not matched.group("desc").strip():
        errors.append(f"提交信息 {subject!r} 的描述为空")
    return errors


def range_subjects(base: str, head: str) -> list[str]:
    """取出 base..head 区间内的提交标题（不含合并提交）。"""
    completed = subprocess.run(
        [
            "git",
            "-c",
            "i18n.logOutputEncoding=utf-8",
            "log",
            "--no-merges",
            "--format=%s",
            f"{base}..{head}",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"读取提交区间失败：{completed.stderr.strip() or base + '..' + head}")
    return [line for line in completed.stdout.splitlines() if line.strip()]


def is_merge_commit(subject: str) -> bool:
    """判断是否为合并 / 回滚类提交（不参与规范校验）。"""
    return subject.startswith(_MERGE_PREFIXES)


def main(argv: list[str] | None = None) -> int:
    """命令行入口：全部通过返回 0，否则打印原因并返回 1。"""
    parser = argparse.ArgumentParser(description="校验分支命名与提交信息是否符合 AGENTS.md §8")
    parser.add_argument("--branch", help="要校验的分支名")
    parser.add_argument("--commit", action="append", default=[], help="要校验的提交信息，可重复")
    parser.add_argument("--range", dest="range_", help="要校验的提交区间，如 origin/main..HEAD")
    args = parser.parse_args(argv)

    problems: list[str] = []

    if args.branch:
        problems.extend(branch_errors(args.branch))

    for subject in args.commit:
        problems.extend(commit_errors(subject))

    if args.range_:
        base, _, head = args.range_.partition("..")
        if not base or not head:
            problems.append(f"提交区间格式错误：{args.range_!r}，应为 base..head")
        else:
            for subject in range_subjects(base, head):
                if is_merge_commit(subject):
                    continue
                problems.extend(commit_errors(subject))

    if not args.branch and not args.commit and not args.range_:
        parser.print_help()
        return 0

    if problems:
        print("Git 规范校验未通过：", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print("Git 规范校验通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
