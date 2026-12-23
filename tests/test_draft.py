"""Tests for the lean draft CLI: reason-first, dual sentence/length lock, tables, multi-word ban."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from draft.cli import main


def _run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    cwd: Path,
    draft_home: Path,
    argv: list[str],
    stdin_text: str | None = None,
) -> tuple[int, str, str]:
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("DRAFT_HOME", str(draft_home))
    if stdin_text is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin_text))
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_full_outline_lifecycle_and_insert_and_single_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work = tmp_path / "repo"
    work.mkdir()
    home = tmp_path / "draft_home"

    code, out, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["init", "outline", "--mode", "outline", "--goal", "写清问题 P"],
    )
    assert code == 0
    assert "outline.md" in out

    code, out, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["ban", "禁写黑话与宽泛词", "--word", "可观测", "--word", "底座", "--word", "三板斧"],
    )
    assert code == 0
    assert "3 个" in out

    code, out, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-r", "起 A 组标题检查整行回显"],
        stdin_text="### A. 铺垫与假对比\n",
    )
    assert code == 0
    assert "末句衔接: ### A. 铺垫与假对比" in out
    assert "[3词]" in out

    code, _, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-r", "写出第一条并包含引号例句句号"],
        stdin_text="1. **碎句合并**：合并重复短句（如“文件没了。消失了。”）。有实际结论的结尾保留。\n",
    )
    assert code == 0

    code, out, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "--after", "1", "-r", "在标题与第一条间插一条说明"],
        stdin_text="先看最常见的铺垫毛病。\n",
    )
    assert code == 0
    assert "位置=#1 之后" in out

    code, out, _ = _run(monkeypatch, capsys, work, home, ["log", "3"])
    assert code == 0
    assert "先看最常见的铺垫毛病" in out
    assert "碎句合并" not in out

    code, _, _ = _run(monkeypatch, capsys, work, home, ["build"])
    assert code == 0
    rendered = (work / "outline.md").read_text(encoding="utf-8")
    assert rendered.index("先看最常见的铺垫毛病") < rendered.index("碎句合并")


def test_markdown_table_checked_by_cell_and_still_enforces_ban(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work = tmp_path / "repo"
    work.mkdir()
    home = tmp_path / "draft_home"

    _run(monkeypatch, capsys, work, home, ["init", "cmp.md", "--mode", "outline"])
    _run(monkeypatch, capsys, work, home, ["ban", "禁写黑话", "--word", "底座"])

    clean_table = (
        "| 维度 | 发文章 | 真实问题 |\n"
        "| --- | --- | --- |\n"
        "| 目标 | 做减法证因果 | 做加法让系统生效 |\n"
        "| 顺序 | P -> M -> E -> G | 选方向再跑最小原型 |\n"
        "| 成本 | 原型昂贵 | 原型成本降百倍 |\n"
    )
    code, out, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-r", "用四行对比表交代两套逻辑的核心差异"],
        stdin_text=clean_table,
    )
    assert code == 0
    assert err == ""
    assert "Markdown 表格" in out

    bad_table = (
        "| 维度 | 说明 |\n"
        "| --- | --- |\n"
        "| 共同点 | 都以底座为先 |\n"
    )
    code, _, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-r", "测试表格内禁词仍会被拦截"],
        stdin_text=bad_table,
    )
    assert code == 2
    assert "底座" in err


def test_dual_lock_thresholds_and_force_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work = tmp_path / "repo"
    work.mkdir()
    home = tmp_path / "draft_home"

    _run(monkeypatch, capsys, work, home, ["init", "note.md", "--mode", "outline"])
    _run(monkeypatch, capsys, work, home, ["ban", "禁用宽泛词", "--word", "可观测"])

    # `--force` before `-r` (stdin) passes and prints warning
    code, out, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "--force", "-r", "测试 force 放在 r 前面并引用禁词"],
        stdin_text="不要在文档里写“可观测”这类宽泛词。\n",
    )
    assert code == 0
    assert "已写入 #1" in out
    assert "warning" in err
    assert "可观测" in err

    # Positional text before `-r` (even with --force) is rejected
    code, _, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "--force", "先写正文再补理由。", "-r", "事后补一条理由说明"],
    )
    assert code == 2
    assert "参数顺序错误" in err

    # 65-char sentence in outline (limit 70) passes without trimming qualifiers
    code, _, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        [
            "add",
            "-r",
            "测试六十五字正常句子可保留限定词通过",
            "1. **保留限定**：在真实实验对照下，先保持固定评测标准与历史切分不变，再观察不同方案在冷启动子组上的真实表现差异。",
        ],
    )
    assert code == 0
    assert err == ""

    # 80+ char semicolon run-on rejected
    long_runon = (
        "2. **超长句测试**：如果仅仅用来抬高语气或者凑工整排比就删掉空话半句；"
        "如果前后两部分各自提供了独立的新信息、或者正在纠正读者的真实误解时，就必须完整保留下来而不能随意删掉。"
    )
    code, _, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-r", "测试八十字超长分号句仍被拦截", long_runon],
    )
    assert code == 2
    assert "第 1 句过长" in err


def test_import_existing_file_edit_undo_and_guide(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work = tmp_path / "repo"
    sub = work / "nested"
    sub.mkdir(parents=True)
    home = tmp_path / "draft_home"

    existing = work / "doc.md"
    existing.write_text("# 标题\n\n第一段正文。\n\n第二段正文。\n", encoding="utf-8")

    code, out, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["init", "doc.md", "--mode", "prose", "--import"],
    )
    assert code == 0
    assert "块数=3" in out

    code, _, err = _run(
        monkeypatch,
        capsys,
        sub,
        home,
        ["edit", "2", "先写新正文。", "-r", "后补一条新理由"],
    )
    assert code == 2
    assert "参数顺序错误" in err

    code, _, _ = _run(
        monkeypatch,
        capsys,
        sub,
        home,
        ["edit", "2", "-r", "把第一段改成实验切分口径", "实验按日期切分，同时看整体与尾部 AUC。"],
    )
    assert code == 0

    code, _, _ = _run(monkeypatch, capsys, sub, home, ["undo"])
    assert code == 0
    code, out, _ = _run(monkeypatch, capsys, sub, home, ["build", "--stdout"])
    assert "第一段正文。" in out

    code, out, _ = _run(monkeypatch, capsys, work, home, ["guide"])
    assert code == 0
    assert "三条硬边界" in out
    assert "禁止在仓库里新建临时草稿" in out


def test_multi_session_same_dir_requires_file_flag_and_build_deactivates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work = tmp_path / "repo"
    work.mkdir()
    home = tmp_path / "draft_home"

    code, out, _ = _run(monkeypatch, capsys, work, home, ["init", "a.md", "--mode", "outline"])
    assert code == 0
    assert "提示" not in out

    code, out, _ = _run(monkeypatch, capsys, work, home, ["init", "b.md", "--mode", "outline"])
    assert code == 0
    assert "2 个进行中草稿" in out
    assert not (work / "a.md").exists()
    assert not (work / "b.md").exists()

    # Bare add in ambiguous directory is rejected cleanly
    code, _, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-r", "试图不带文件参数直接写入"],
        stdin_text="这句不应该写入任何文件。\n",
    )
    assert code == 1
    assert "a.md" in err and "b.md" in err
    assert "-f" in err

    # Status lists all active sessions without failing
    code, out, _ = _run(monkeypatch, capsys, work, home, ["status"])
    assert code == 0
    assert "a.md" in out and "b.md" in out

    # Reason-first check still works when -f appears before or after subcommand
    code, _, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["-f", "a.md", "add", "先写正文。", "-r", "后补一条理由说明"],
    )
    assert code == 2
    assert "参数顺序错误" in err

    code, _, err = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-f", "a.md", "先写正文。", "-r", "后补一条理由说明"],
    )
    assert code == 2
    assert "参数顺序错误" in err

    # Explicit -f before and after subcommand isolate sessions cleanly
    code, _, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["-f", "a.md", "add", "-r", "写入文档 A 的第一句"],
        stdin_text="文档 A 第一句。\n",
    )
    assert code == 0

    code, _, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-f", "b.md", "-r", "写入文档 B 的第一句"],
        stdin_text="文档 B 第一句。\n",
    )
    assert code == 0

    # Building a.md deactivates it, restoring single-session ergonomics for b.md
    code, _, _ = _run(monkeypatch, capsys, work, home, ["-f", "a.md", "build"])
    assert code == 0
    assert (work / "a.md").read_text(encoding="utf-8") == "文档 A 第一句。\n"

    code, _, _ = _run(
        monkeypatch,
        capsys,
        work,
        home,
        ["add", "-r", "A 导出后 B 可直接免参数续写"],
        stdin_text="文档 B 第二句。\n",
    )
    assert code == 0

    # Even after build, a.md can still be reopened explicitly via -f
    code, out, _ = _run(monkeypatch, capsys, work, home, ["log", "-f", "a.md", "--full"])
    assert code == 0
    assert "文档 A 第一句。" in out

    # Close removes b.md from active list without writing b.md
    code, out, _ = _run(monkeypatch, capsys, work, home, ["close"])
    assert code == 0
    assert "剩余 0 个" in out
    assert not (work / "b.md").exists()


def _parallel_worker(args: tuple[str, str, str, bool]) -> tuple[int, str]:
    import os
    import subprocess
    import sys

    cwd_str, home_str, fname, use_flag = args
    env = os.environ.copy()
    env["DRAFT_HOME"] = home_str

    def run_cli(cli_args: list[str]) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "draft.cli", *cli_args],
            cwd=cwd_str,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"failed {cli_args}: rc={proc.returncode} err={proc.stderr}")

    run_cli(["init", fname, "--mode", "outline", "--goal", f"并发测试 {fname}"])
    prefix = ["-f", fname] if use_flag else []
    for idx in range(1, 6):
        run_cli([*prefix, "add", "-r", f"{fname} 第 {idx} 条测试内容", f"{idx}. {fname} 条目 {idx}。"])
    run_cli([*prefix, "build"])
    return 0, fname


def test_multiprocess_concurrent_same_dir_and_cross_dir(tmp_path: Path) -> None:
    from concurrent.futures import ProcessPoolExecutor

    home = tmp_path / "shared_draft_home"
    same_dir = tmp_path / "shared_repo"
    same_dir.mkdir()

    jobs: list[tuple[str, str, str, bool]] = [
        (str(same_dir), str(home), f"doc_{i}.md", True) for i in range(4)
    ]
    for i in range(4):
        d = tmp_path / f"repo_{i}"
        d.mkdir()
        jobs.append((str(d), str(home), "alone.md", False))

    with ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_parallel_worker, jobs))

    assert len(results) == 8
    for i in range(4):
        text = (same_dir / f"doc_{i}.md").read_text(encoding="utf-8")
        for idx in range(1, 6):
            assert f"{idx}. doc_{i}.md 条目 {idx}。" in text
    for i in range(4):
        text = (tmp_path / f"repo_{i}" / "alone.md").read_text(encoding="utf-8")
        for idx in range(1, 6):
            assert f"{idx}. alone.md 条目 {idx}。" in text
