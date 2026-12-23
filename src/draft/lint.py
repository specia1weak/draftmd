"""Minimal structural lint checks: sentence count + single-sentence length + tables."""

from __future__ import annotations

import re

from draft.models import MODES, BanRule

FILLER_REASONS = (
    "补充说明",
    "进一步解释",
    "进一步说明",
    "继续说明",
    "继续解释",
    "总结前文",
    "补充上一句",
    "展开说明",
    "expand on previous",
    "further explain",
    "add details",
)

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
_CODE_SPAN_RE = re.compile(r"`[^`]*`")
_URL_RE = re.compile(r"https?://\S+")
_QUOTED_RE = re.compile(r"“[^”]*”|「[^」]*」|\"[^\"]*\"")
_MD_MARKUP_RE = re.compile(r"\*\*|__|~~")
_HEADING_PREFIX_RE = re.compile(r"^\s*#{1,6}\s+")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
_DECIMAL_OR_SEC_RE = re.compile(r"(?:\d+|§\d+|[A-Z])\.\d*")
_TABLE_SEP_RE = re.compile(r"^\|(?:\s*:?-{3,}:?\s*\|)+$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _strip_for_prose_budget(text: str) -> str:
    cleaned = _FENCED_CODE_RE.sub("", text)
    cleaned = _CODE_SPAN_RE.sub("", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _MD_MARKUP_RE.sub("", cleaned)
    return cleaned


def prose_length(text: str) -> int:
    """Consistent character count used by CLI output and log views."""
    return len(_strip_for_prose_budget(text.strip()).strip())


def is_markdown_table(text: str) -> bool:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if len(lines) < 2:
        return False
    if not all(line.startswith("|") and line.endswith("|") for line in lines):
        return False
    return any(_TABLE_SEP_RE.match(line) for line in lines[1:])


def _strip_quotes(text: str) -> str:
    return _QUOTED_RE.sub("", text)


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences while ignoring quotes, code, URLs, and heading prefixes."""
    raw = _strip_for_prose_budget(text).strip()
    if not raw:
        return []

    sentences: list[str] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _HEADING_PREFIX_RE.match(line):
            heading_body = _HEADING_PREFIX_RE.sub("", line).strip()
            if heading_body:
                sentences.append(heading_body)
            continue

        body = _LIST_PREFIX_RE.sub("", line).strip()
        unquoted = _strip_quotes(body).strip()
        effective = unquoted if unquoted else body
        protected = _DECIMAL_OR_SEC_RE.sub(lambda m: m.group(0).replace(".", ""), effective)
        parts = [
            p.strip()
            for p in re.split(r"[。！？!?]+|\.\s+|\.$", protected)
            if p.strip()
        ]
        if parts:
            sentences.extend(parts)
        elif effective:
            sentences.append(effective)

    return sentences


def last_sentence(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        return ""
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    tail = lines[-1]
    if _HEADING_PREFIX_RE.match(tail):
        return tail
    if is_markdown_table(stripped):
        return f"[Markdown 表格，共 {len(lines)} 行]"

    chunks: list[str] = []
    buf: list[str] = []
    quote_stack: list[str] = []
    pairs = {"“": "”", "「": "」", '"': '"'}
    closers = {"”": "“", "」": "「"}
    for i, ch in enumerate(tail):
        buf.append(ch)
        if ch in pairs and not (ch == '"' and quote_stack and quote_stack[-1] == '"'):
            quote_stack.append(ch)
        elif ch == '"' and quote_stack and quote_stack[-1] == '"':
            quote_stack.pop()
        elif ch in closers and quote_stack and quote_stack[-1] == closers[ch]:
            quote_stack.pop()
        elif not quote_stack and ch in "。！？!?":
            chunks.append("".join(buf).strip())
            buf = []
        elif not quote_stack and ch == "." and (i + 1 == len(tail) or tail[i + 1] == " "):
            chunks.append("".join(buf).strip())
            buf = []
    rem = "".join(buf).strip()
    if rem:
        chunks.append(rem)
    return chunks[-1] if chunks else tail


def check_reason(reason: str) -> list[str]:
    issues: list[str] = []
    r = reason.strip()
    if not r:
        return ["reason 不能为空，需写清这块新增了什么信息。"]

    r_lower = r.lower()
    is_filler = False
    for filler in FILLER_REASONS:
        if r_lower == filler or (len(r) <= len(filler) + 4 and filler in r_lower):
            issues.append(f"reason 过于敷衍（命中“{filler}”），需写明具体信息增量。")
            is_filler = True
            break

    if not is_filler and len(r) < 6:
        issues.append(f"reason 太短（{len(r)} 字，至少 6 字），需写清这块新增了什么信息。")

    return issues


def _check_table_block(stripped: str, mode_name: str) -> list[str]:
    issues: list[str] = []
    cfg = MODES[mode_name]
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    for row_idx, line in enumerate(lines, 1):
        if _TABLE_SEP_RE.match(line):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        for col_idx, cell in enumerate(cells, 1):
            prose = _strip_for_prose_budget(cell).strip()
            if not prose:
                continue
            has_cjk = bool(_CJK_RE.search(prose))
            max_cell = cfg.max_sentence_chars_zh if has_cjk else cfg.max_sentence_chars_en
            if len(prose) > max_cell:
                issues.append(
                    f"表格第 {row_idx} 行第 {col_idx} 列过长（{len(prose)} 字 > 上限 {max_cell} 字），精简单元格文字。"
                )
    return issues


def check_block(
    text: str,
    mode_name: str,
    bans: list[BanRule],
) -> list[str]:
    issues: list[str] = []
    cfg = MODES[mode_name]
    stripped = text.strip()
    if not stripped:
        return ["正文不能为空。"]

    if is_markdown_table(stripped):
        issues.extend(_check_table_block(stripped, mode_name))
    else:
        prose = _strip_for_prose_budget(stripped).strip()
        has_cjk = bool(_CJK_RE.search(prose))

        sentences = split_sentences(stripped)
        if len(sentences) > cfg.max_sentences:
            issues.append(
                f"单块句子过多：{len(sentences)} 句 > 上限 {cfg.max_sentences} 句（{mode_name} 模式）。"
            )

        max_sent = cfg.max_sentence_chars_zh if has_cjk else cfg.max_sentence_chars_en
        for idx, sent in enumerate(sentences, 1):
            if len(sent) > max_sent:
                issues.append(
                    f"第 {idx} 句过长（不含引号例句和标记共 {len(sent)} 字 > 上限 {max_sent} 字），拆成短句或拆块。"
                )

    for ban in bans:
        for word in ban.words:
            if word in stripped:
                issues.append(f"命中本篇禁词“{word}”（规则：{ban.note}）。")

    return issues
