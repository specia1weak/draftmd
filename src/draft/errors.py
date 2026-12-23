"""Custom exceptions for draft."""


class DraftError(Exception):
    """Base error for draft CLI operations."""


class SessionNotFoundError(DraftError):
    """Raised when no draft session is active in the current working directory."""


class AmbiguousSessionError(DraftError):
    """Raised when multiple draft sessions are active in the same directory without -f."""

    def __init__(self, cwd_dir: str, targets: list[str]) -> None:
        self.cwd_dir = cwd_dir
        self.targets = targets
        lines = [
            f"目录 {cwd_dir} 下同时有 {len(targets)} 个进行中的草稿，请用 `-f <file.md>` 指定目标："
        ]
        lines.extend(f"  - {t}" for t in targets)
        lines.append("若某份草稿已中断废弃，可运行 `draft close -f <file.md>` 移出进行中列表。")
        super().__init__("\n".join(lines))


class LintError(DraftError):
    """Raised when a reason or text block fails hard lint checks."""

    def __init__(self, issues: list[str]) -> None:
        self.issues = issues
        super().__init__("\n".join(f"- {issue}" for issue in issues))
