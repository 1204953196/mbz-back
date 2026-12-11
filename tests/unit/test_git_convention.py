"""Git 规范校验脚本单测（AGENTS.md §8：分支命名 + 提交信息）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.check_git_convention import (
    SCOPES,
    branch_errors,
    commit_errors,
    is_merge_commit,
    main,
    range_subjects,
)

# ---------- 分支命名 ----------


@pytest.mark.parametrize(
    "name",
    [
        "feat/sales-lead-capture",
        "fix/practice-history-review",
        "feat/teaching-chunk-builder",
        "fix/deploy-ci-ruff-gate",
    ],
)
def test_valid_branch_names_pass(name: str):
    """合规分支名不报错。"""
    assert branch_errors(name) == []


@pytest.mark.parametrize(
    ("name", "keyword"),
    [
        ("feature/sales-lead-capture", "前缀"),
        ("chore/sales-lead-capture", "前缀"),
        ("feat/sales", "short-desc"),
        ("feat/unknown-domain-fix", "白名单"),
        ("", "为空"),
    ],
)
def test_invalid_branch_names_reported(name: str, keyword: str):
    """不合规分支名给出可读原因。"""
    errors = branch_errors(name)
    assert errors
    assert any(keyword in item for item in errors)


# ---------- 提交信息 ----------


@pytest.mark.parametrize(
    "subject",
    [
        "feat(sales): 开放聊天接口并保存营销会话",
        "fix(practice): 修复判分汇总的百分制换算",
        "chore(deploy): 把 ruff 纳入 CI 门禁",
        "docs(shared): 补充字段契约说明",
        "test(grading): 固化主观题批改用例",
    ],
)
def test_valid_commit_messages_pass(subject: str):
    """合规提交信息不报错。"""
    assert commit_errors(subject) == []


@pytest.mark.parametrize(
    ("subject", "keyword"),
    [
        ("调整", "格式"),
        ("feat(sales):开放聊天接口", "格式"),
        ("feat(sales)", "格式"),
        ("feat(sales): ", "格式"),
        ("feat(unknown): 越界领域", "scope"),
        ("wip(sales): 非法 type", "type"),
        ("feat: 缺少 scope", "scope"),
    ],
)
def test_invalid_commit_messages_reported(subject: str, keyword: str):
    """不合规提交信息给出可读原因。"""
    errors = commit_errors(subject)
    assert errors
    assert any(keyword in item for item in errors)


def test_commit_without_scope_is_rejected():
    """缺 scope 的提交信息必须被拦下（AGENTS.md §8 强制带 scope）。"""
    errors = commit_errors("feat: 缺少 scope 的提交")
    assert errors
    assert any("scope" in item for item in errors)


def test_scope_whitelist_covers_agreed_domains():
    """scope 白名单与 AGENTS.md §8 一致。"""
    assert "sales" in SCOPES
    assert "practice" in SCOPES
    assert "deploy" in SCOPES


def test_merge_commits_are_skipped():
    """合并 / 回滚提交不参与规范校验。"""
    assert is_merge_commit("Merge pull request #2 from 1204953196/feature-lsm")
    assert is_merge_commit("Revert \"feat(sales): 开放聊天接口\"")
    assert not is_merge_commit("feat(sales): 正常提交")


# ---------- 命令行入口 ----------


def test_main_returns_zero_when_valid():
    """全部合规时返回 0。"""
    assert main(["--branch", "feat/sales-lead-capture", "--commit", "feat(sales): 正常提交"]) == 0


def test_main_returns_one_when_invalid():
    """存在违规时返回 1。"""
    assert main(["--branch", "feature/sales", "--commit", "调整"]) == 1


def test_main_without_arguments_is_noop():
    """不带参数时不报错（仅打印帮助）。"""
    assert main([]) == 0


def _make_repo_with_chinese_commit(path: Path) -> None:
    """在临时仓库里造一个中文提交，用于验证读取时的编码。"""
    def run(*args: str) -> None:
        subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)

    run("init", "-q")
    run("config", "user.email", "ci@example.com")
    run("config", "user.name", "ci")
    (path / "a.txt").write_text("x", encoding="utf-8")
    run("add", "a.txt")
    run("commit", "-q", "-m", "chore(sales): 初始提交")
    run("commit", "-q", "--allow-empty", "-m", "feat(sales): 中文提交信息")


def test_range_subjects_handles_chinese_commit_messages(tmp_path, monkeypatch):
    """读取含中文的提交信息不得因编码问题崩溃（Windows 默认 GBK）。"""
    _make_repo_with_chinese_commit(tmp_path)
    monkeypatch.chdir(tmp_path)
    subjects = range_subjects("HEAD~1", "HEAD")
    assert subjects == ["feat(sales): 中文提交信息"]
    assert all(isinstance(item, str) for item in subjects)
