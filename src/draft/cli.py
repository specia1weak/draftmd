"""Command-line interface for draft."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from draft.errors import DraftError, LintError
from draft.lint import check_block, check_reason, last_sentence, prose_length
from draft.models import MODES, BanRule, Block, Session
from draft.store import (
    atomic_write_text,
    deactivate_target,
    format_target_label,
    init_session,
    list_active_targets,
    load_session,
    resolve_session_target,
    update_session,
)

AGENT_GUIDE = """# `draft` 精写模式操作手册（Agent 用）

适用场景：论文引言与摘要、rebuttal、核心总纲、关键说明文档等愿意花多轮调用打磨的 Markdown 文稿。
不要用于：写代码、日常聊天、普通流水账记录。

## 三条硬边界

- **先理由后正文**：`draft add`（及改理由时的 `draft edit`）必须把 `-r "<理由>"` 写在正文之前，先写正文后补 `-r` 会直接拒收。
- **句数 + 单句字数双锁**：`outline` 限 2 句 / 每句 70 中文字，`prose` 限 3 句 / 每句 75 中文字，`rebuttal` 限 3 句 / 每句 80 中文字（跳过引号例句、代码块和 Markdown 标记；Markdown 表格按单元格查字数，仍严查禁词）。
- **本篇禁区**：`draft ban` 记下明确不写什么，支持重复传 `--word` 一次挂多个精确禁词。

## 标准流程

1. 绑定最终目标文件（已有 `.md` 想局部改稿时加 `--import`）：
   `draft init <file.md> --mode <prose|outline|rebuttal> --goal "<一句话目标>" [--import]`
2. 动笔前先立禁区（可一次挂多个 `--word`）：
   `draft ban "不写黑话比喻" --word "底座" --word "三板斧"`
3. 逐块写入，`-r` 必须写在正文之前，正文走 heredoc；中间插块用 `--after <id>` 或 `--before <id>`：
   ```bash
   draft add -r "<这块新增了什么信息>" [--after <id>] <<'EOF'
   正文内容
   EOF
   ```
4. 写完一节主动跑一次 `draft log`（只看 `id + 字数 + reason` 骨架），查跨节重复和篇幅分配；单看某块用 `draft log <id>`，修改用 `draft edit <id>`（语义变了同步更新 `-r`），删除用 `draft rm <id>`，撤回用 `draft undo`。
5. 全部写完后运行 `draft build` 导出纯 Markdown（不留 `reason` 元数据，同时自动结束活跃状态）；只预览不落盘用 `draft build --stdout`。核对全文用 `draft log --full`。

## 多 Agent 并行与收尾

- 目录里只有一个进行中的草稿时可省略 `-f`；同一目录并行写多个文件时，程序会自动拦截未带 `-f` 的命令，统一加 `-f <file.md>` 指定目标（放在子命令前后均可，如 `draft -f a.md add -r "..."`）。
- 导出完成后草稿自动退出进行中列表（状态仍保留，带 `-f` 随时可续改）；中断放弃的草稿用 `draft close -f <file.md>` 清理。

## 必须遵守

- 禁止在仓库里新建临时草稿 `.md`：始终直接 `init` 最终目标文件（改已有文件加 `--import`），预览用 `draft build --stdout`。
- 改稿时先看全局结构删跨节重复，不要 1:1 逐行词面翻译，也不要为了凑字数删掉关键限定词（如“固定”“几乎”）。
- 返回退出码 2（校验拒收）时，默认按报错拆短句、拆块或改写；只有确属合理例外（如引用字面反例）才加 `--force`，程序会打印 warning 放行。
- 精写模式下，不要绕过 `draft` 直接用写文件工具一口气覆盖目标 `.md`。
"""

_GLOBAL_VALUE_FLAGS = {"-f", "--file"}
_ADD_VALUE_FLAGS = {"-f", "--file", "-r", "--reason", "--after", "--before"}
_EDIT_VALUE_FLAGS = {"-f", "--file", "-r", "--reason"}


def _read_text_arg(arg: str | None) -> str:
    if arg is not None and arg != "-":
        return arg
    if sys.stdin.isatty():
        raise DraftError("未提供正文参数，且标准输入为空；请传正文参数或通过 heredoc/stdin 输入。")
    return sys.stdin.read()


def _is_list_or_indented(text: str) -> bool:
    first = text.splitlines()[0] if text.splitlines() else ""
    stripped = first.lstrip()
    return first.startswith(" ") or stripped.startswith(("-", "*", "+")) or (
        len(stripped) >= 3 and stripped[0].isdigit() and ". " in stripped[:5]
    )


def _split_import_chunks(content: str, mode: str) -> list[str]:
    chunks: list[str] = []
    if mode == "outline":
        buf: list[str] = []
        in_code = False
        for line in content.splitlines():
            if line.strip().startswith("```"):
                in_code = not in_code
                buf.append(line)
                continue
            if in_code:
                buf.append(line)
                continue
            if not line.strip():
                if buf:
                    chunks.append("\n".join(buf).strip("\n"))
                    buf = []
                continue
            if _is_list_or_indented(line) or line.lstrip().startswith("#"):
                if buf:
                    chunks.append("\n".join(buf).strip("\n"))
                    buf = []
                chunks.append(line)
            else:
                buf.append(line)
        if buf:
            chunks.append("\n".join(buf).strip("\n"))
    else:
        for para in content.split("\n\n"):
            p = para.strip("\n")
            if p.strip():
                chunks.append(p)
    return chunks


def render_markdown(session: Session) -> str:
    if not session.blocks:
        return ""
    out: list[str] = []
    for idx, blk in enumerate(session.blocks):
        chunk = blk.text.strip("\n")
        if idx == 0:
            out.append(chunk)
            continue
        prev = session.blocks[idx - 1].text.strip("\n")
        if session.mode == "outline" and _is_list_or_indented(prev) and _is_list_or_indented(chunk):
            out.append("\n" + chunk)
        else:
            out.append("\n\n" + chunk)
    return "".join(out) + "\n"


def _print_bans(session: Session, *, compact: bool = False) -> None:
    if not session.bans:
        return
    if compact:
        items = [
            f"{i}.{b.note}" + (f"[{len(b.words)}词]" if b.words else "")
            for i, b in enumerate(session.bans, 1)
        ]
        print("禁区: " + " | ".join(items))
        return
    print("本篇不写清单 (ban):")
    for i, b in enumerate(session.bans, 1):
        suffix = f" [禁词: {', '.join(b.words)}]" if b.words else ""
        print(f"  {i}. {b.note}{suffix}")


def _handle_issues(issues: list[str], *, force: bool) -> None:
    if not issues:
        return
    if not force:
        raise LintError(issues)
    print("warning（已通过 --force 放行）：", file=sys.stderr)
    for issue in issues:
        print(f"  - {issue}", file=sys.stderr)


def cmd_guide(_args: argparse.Namespace) -> int:
    print(AGENT_GUIDE.strip())
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    cwd = Path.cwd()

    def _populate_import(session: Session, target: Path) -> None:
        if not args.do_import:
            return
        if not target.exists():
            raise DraftError(f"无法导入，文件不存在：{target}")
        raw = target.read_text(encoding="utf-8")
        chunks = _split_import_chunks(raw, session.mode)
        for idx, chunk in enumerate(chunks, 1):
            session.blocks.append(
                Block(id=session.next_id, reason=f"导入自原文件第 {idx} 块", text=chunk)
            )
            session.next_id += 1

    session, target, active = init_session(
        cwd,
        args.file,
        mode=args.mode,
        goal=args.goal or "",
        on_create=_populate_import,
    )

    print(f"已初始化草稿 -> {target} (mode={session.mode}, 块数={len(session.blocks)})")
    if session.goal:
        print(f"目标: {session.goal}")
    if len(active) > 1:
        label = format_target_label(cwd, target)
        print(f"提示: 当前目录已有 {len(active)} 个进行中草稿，后续命令请带 `-f {label}`。")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cwd = Path.cwd()
    file_arg: str | None = getattr(args, "file", None)
    if not file_arg:
        matched_dir, active = list_active_targets(cwd)
        if matched_dir is not None and len(active) > 1:
            print(f"目录 {matched_dir} 下有 {len(active)} 个进行中草稿（请用 `-f <file.md>` 指定操作对象）：")
            for p in active:
                sess = load_session(cwd, str(p))
                label = format_target_label(cwd, p)
                goal_part = f" | 目标: {sess.goal}" if sess.goal else ""
                print(f"  - {label} (mode={sess.mode}, 块数={len(sess.blocks)}{goal_part})")
            return 0

    session = load_session(cwd, file_arg)
    print(f"目标文件: {session.target}")
    print(f"模式: {session.mode} | 块数: {len(session.blocks)}")
    if session.goal:
        print(f"目标: {session.goal}")
    _print_bans(session, compact=False)
    if session.blocks:
        tail = session.blocks[-1]
        print(f"最后一句 (#{tail.id}): {last_sentence(tail.text)}")
    return 0


def cmd_ban(args: argparse.Namespace) -> int:
    words = [w.strip() for w in (args.words or []) if w.strip()]
    note = args.note.strip()

    def _mutate(session: Session) -> int:
        session.push_history()
        session.bans.append(BanRule(note=note, words=words))
        return len(session.bans)

    _, count = update_session(Path.cwd(), getattr(args, "file", None), _mutate)
    print(f"已添加不写规则 #{count}: {note}")
    if words:
        print(f"绑定精确禁词 ({len(words)} 个): {', '.join(words)}")
    return 0


def cmd_unban(args: argparse.Namespace) -> int:
    def _mutate(session: Session) -> str:
        idx = args.index - 1
        if idx < 0 or idx >= len(session.bans):
            raise DraftError(f"ban 编号超出范围：{args.index}")
        session.push_history()
        removed = session.bans.pop(idx)
        return removed.note

    _, note = update_session(Path.cwd(), getattr(args, "file", None), _mutate)
    print(f"已移除不写规则: {note}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    if args.after is not None and args.before is not None:
        raise DraftError("--after 和 --before 不能同时指定。")

    text = _read_text_arg(args.text).strip("\n")
    reason = args.reason.strip()

    def _mutate(session: Session) -> tuple[Block, str]:
        issues = check_reason(reason) + check_block(text, session.mode, session.bans)
        _handle_issues(issues, force=args.force)

        insert_idx = len(session.blocks)
        pos_desc = "末尾"
        if args.after is not None:
            found = next((i for i, b in enumerate(session.blocks) if b.id == args.after), None)
            if found is None:
                raise DraftError(f"找不到块 #{args.after}")
            insert_idx = found + 1
            pos_desc = f"#{args.after} 之后"
        elif args.before is not None:
            found = next((i for i, b in enumerate(session.blocks) if b.id == args.before), None)
            if found is None:
                raise DraftError(f"找不到块 #{args.before}")
            insert_idx = found
            pos_desc = f"#{args.before} 之前"

        session.push_history()
        blk = Block(id=session.next_id, reason=reason, text=text)
        session.next_id += 1
        session.blocks.insert(insert_idx, blk)
        return blk, pos_desc

    session, (blk, pos_desc) = update_session(Path.cwd(), getattr(args, "file", None), _mutate)
    print(
        f"已写入 #{blk.id}（正文 {prose_length(blk.text)} 字，位置={pos_desc}，共 {len(session.blocks)} 块）"
    )
    print(f"末句衔接: {last_sentence(blk.text)}")
    _print_bans(session, compact=True)
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    session = load_session(Path.cwd(), getattr(args, "file", None))
    if not session.blocks:
        print("(空草稿)")
        return 0
    if args.id is not None:
        blk = next((b for b in session.blocks if b.id == args.id), None)
        if blk is None:
            raise DraftError(f"找不到块 #{args.id}")
        print(f"[#{blk.id}] ({prose_length(blk.text)}字) {blk.reason}")
        for line in blk.text.splitlines():
            print(f"    {line}")
        return 0

    for blk in session.blocks:
        print(f"[#{blk.id}] ({prose_length(blk.text)}字) {blk.reason}")
        if args.full:
            for line in blk.text.splitlines():
                print(f"    {line}")
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    provided_text: str | None = (
        _read_text_arg(args.text).strip("\n")
        if (args.text is not None or not sys.stdin.isatty())
        else None
    )

    def _mutate(session: Session) -> Block:
        target_blk = next((b for b in session.blocks if b.id == args.id), None)
        if target_blk is None:
            raise DraftError(f"找不到块 #{args.id}")

        new_reason = args.reason.strip() if args.reason else target_blk.reason
        new_text = provided_text if provided_text is not None else target_blk.text

        issues = check_reason(new_reason) + check_block(new_text, session.mode, session.bans)
        _handle_issues(issues, force=args.force)

        session.push_history()
        target_blk.reason = new_reason
        target_blk.text = new_text
        return target_blk

    _, target_blk = update_session(Path.cwd(), getattr(args, "file", None), _mutate)
    print(f"已更新 #{target_blk.id}（正文 {prose_length(target_blk.text)} 字）")
    return 0


def cmd_rm(args: argparse.Namespace) -> int:
    def _mutate(session: Session) -> int:
        before = len(session.blocks)
        remaining = [b for b in session.blocks if b.id != args.id]
        if len(remaining) == before:
            raise DraftError(f"找不到块 #{args.id}")
        session.push_history()
        session.blocks = remaining
        return len(session.blocks)

    _, count = update_session(Path.cwd(), getattr(args, "file", None), _mutate)
    print(f"已删除 #{args.id}（剩余 {count} 块）")
    return 0


def cmd_undo(args: argparse.Namespace) -> int:
    def _mutate(session: Session) -> int:
        if not session.restore_last():
            raise DraftError("没有可撤回的历史步骤。")
        return len(session.blocks)

    _, count = update_session(Path.cwd(), getattr(args, "file", None), _mutate)
    print(f"已撤回上一步（当前共 {count} 块）")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    cwd = Path.cwd()
    file_arg: str | None = getattr(args, "file", None)
    session = load_session(cwd, file_arg)
    rendered = render_markdown(session)
    if args.stdout:
        sys.stdout.write(rendered)
        return 0

    out_path = Path(session.target)
    atomic_write_text(out_path, rendered)
    deactivate_target(cwd, out_path)
    print(f"已导出 {len(session.blocks)} 块 -> {out_path}（已结束活跃状态，带 -f 随时可续改）")
    return 0


def cmd_close(args: argparse.Namespace) -> int:
    cwd = Path.cwd()
    target = resolve_session_target(cwd, getattr(args, "file", None))
    removed, remaining = deactivate_target(cwd, target)
    if not removed:
        print(f"草稿已不在进行中列表：{target}")
        return 0
    print(f"已关闭进行中状态 -> {target}（当前目录剩余 {len(remaining)} 个进行中草稿）")
    return 0


def _add_file_option(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "-f",
        "--file",
        default=argparse.SUPPRESS,
        help="显式指定目标 Markdown 文件（同目录多草稿并行时必填）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="draft",
        description="Git 风格的 Markdown 增量起草工具（先理由后正文，句数+单句长双锁，骨架审稿，支持多 Agent 并行）。",
        epilog="Agent 精写模式：先运行 `draft guide` 获取完整操作手册并按流程执行。",
    )
    parser.add_argument(
        "-f",
        "--file",
        default=None,
        help="显式指定目标 Markdown 文件（同目录多草稿并行时必填，可放子命令前后）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_guide = sub.add_parser("guide", help="输出 Agent 精写模式操作手册（按需注入上下文）")
    p_guide.set_defaults(func=cmd_guide)

    p_init = sub.add_parser("init", help="初始化或绑定目标 Markdown 文件")
    p_init.add_argument("file", help="目标 Markdown 文件路径（缺省后缀自动补 .md）")
    p_init.add_argument("--mode", choices=sorted(MODES.keys()), default="prose", help="文体模式")
    p_init.add_argument("--goal", default="", help="一句话说明这篇文档的目标")
    p_init.add_argument(
        "--import",
        dest="do_import",
        action="store_true",
        help="导入已存在文件的段落/条目作为初始块",
    )
    p_init.set_defaults(func=cmd_init)

    p_status = sub.add_parser("status", help="查看当前草稿目标、模式、不写清单与末句")
    _add_file_option(p_status)
    p_status.set_defaults(func=cmd_status)

    p_ban = sub.add_parser("ban", help="记录本篇明确不写的内容，可重复 --word 挂多个精确禁词")
    _add_file_option(p_ban)
    p_ban.add_argument("note", help="不写规则描述")
    p_ban.add_argument(
        "--word",
        dest="words",
        action="append",
        default=[],
        help="可重复传参：正文出现该词时拦截（合理例外可 --force 警告放行）",
    )
    p_ban.set_defaults(func=cmd_ban)

    p_unban = sub.add_parser("unban", help="按序号移除一条不写规则")
    _add_file_option(p_unban)
    p_unban.add_argument("index", type=int, help="规则序号（从 1 开始）")
    p_unban.set_defaults(func=cmd_unban)

    p_add = sub.add_parser("add", help="追加或插入一个语义块（-r 必须先于正文，正文走参数或 stdin）")
    _add_file_option(p_add)
    p_add.add_argument("-r", "--reason", required=True, help="这一块新增了什么信息")
    p_add.add_argument("--after", type=int, default=None, help="插入到指定块编号之后")
    p_add.add_argument("--before", type=int, default=None, help="插入到指定块编号之前")
    p_add.add_argument("--force", action="store_true", help="遇到合理例外时打印 warning 并放行")
    p_add.add_argument("text", nargs="?", default=None, help="正文内容（省略或传 - 则读 stdin）")
    p_add.set_defaults(func=cmd_add)

    p_log = sub.add_parser("log", help="默认只看理由骨架，传编号单看某块，--full 看全文")
    _add_file_option(p_log)
    p_log.add_argument("id", type=int, nargs="?", default=None, help="可选：只查看指定块的理由和原文")
    p_log.add_argument("--full", action="store_true", help="输出所有块的理由和原文")
    p_log.set_defaults(func=cmd_log)

    p_edit = sub.add_parser("edit", help="重写指定块的 reason 或正文")
    _add_file_option(p_edit)
    p_edit.add_argument("id", type=int, help="块编号")
    p_edit.add_argument("-r", "--reason", default=None, help="新的 reason（需写在正文之前）")
    p_edit.add_argument("--force", action="store_true", help="遇到合理例外时打印 warning 并放行")
    p_edit.add_argument("text", nargs="?", default=None, help="新的正文（传 - 从 stdin 读取）")
    p_edit.set_defaults(func=cmd_edit)

    p_rm = sub.add_parser("rm", help="删除指定块")
    _add_file_option(p_rm)
    p_rm.add_argument("id", type=int, help="块编号")
    p_rm.set_defaults(func=cmd_rm)

    p_undo = sub.add_parser("undo", help="撤回上一步写入、修改、删除或 ban 变更")
    _add_file_option(p_undo)
    p_undo.set_defaults(func=cmd_undo)

    p_build = sub.add_parser("build", help="导出纯 Markdown 到目标文件并结束活跃状态")
    _add_file_option(p_build)
    p_build.add_argument("--stdout", action="store_true", help="输出到标准输出而不写文件")
    p_build.set_defaults(func=cmd_build)

    p_close = sub.add_parser("close", help="将中断或废弃的草稿移出当前目录进行中列表")
    _add_file_option(p_close)
    p_close.set_defaults(func=cmd_close)

    return parser


def _positional_args_before_reason(rest: list[str], value_flags: set[str]) -> tuple[bool, int]:
    """Return (has_reason, count_of_positional_args_before_reason)."""
    pos_count = 0
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok in ("-r", "--reason") or tok.startswith("--reason="):
            return True, pos_count
        if tok == "--":
            break
        if tok in value_flags:
            i += 2
            continue
        if tok.startswith("--") and "=" in tok:
            i += 1
            continue
        if tok.startswith("-") and tok != "-":
            i += 1
            continue
        pos_count += 1
        i += 1
    return False, pos_count


def _find_subcommand(argv: list[str]) -> tuple[str | None, list[str]]:
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in _GLOBAL_VALUE_FLAGS:
            i += 2
            continue
        if tok.startswith("--file="):
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok, argv[i + 1 :]
    return None, []


def _check_reason_first_order(argv: list[str]) -> None:
    if not argv or "-h" in argv or "--help" in argv:
        return
    cmd, rest = _find_subcommand(argv)
    if cmd == "add":
        has_reason, pos_before = _positional_args_before_reason(rest, _ADD_VALUE_FLAGS)
        if has_reason and pos_before > 0:
            raise LintError(
                ["参数顺序错误：draft add 必须先把 `-r <理由>` 写在正文之前，禁止先写正文后补理由。"]
            )
    elif cmd == "edit":
        has_reason, pos_before = _positional_args_before_reason(rest, _EDIT_VALUE_FLAGS)
        if has_reason and pos_before > 1:
            raise LintError(
                ["参数顺序错误：draft edit 同时改理由和正文时，`-r <理由>` 必须写在正文之前。"]
            )


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        _check_reason_first_order(raw_argv)
        parser = build_parser()
        args = parser.parse_args(raw_argv)
        return int(args.func(args))
    except LintError as exc:
        print("校验未通过，已拒收：", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 2
    except DraftError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
