# draft

给高价值中文/英文 Markdown 文稿（论文核心段、rebuttal、总纲、关键说明）用的命令行起草工具。

只锁三条物理上绕不过去的硬边界：
1. **先理由后正文**：`-r` 必须写在正文之前（允许 `--force`/`--after` 等选项放前面，禁止先写正文后补 `-r`）。
2. **句数 + 单句长双锁**：`outline` 限 2 句 / 70 中文字，`prose` 限 3 句 / 75 中文字，`rebuttal` 限 3 句 / 80 中文字（自动跳过引号例句、代码块和 Markdown 标记；Markdown 表格按单元格查字数）。
3. **禁区常驻与精确禁词**：`draft ban` 记下不写什么，支持重复传 `--word` 挂多个精确禁词（合理例外可用 `--force` 打印 warning 放行）。

配合 `draft log`（默认只看 `id + 字数 + reason` 骨架）、`draft log <id>`、`draft edit`、`draft add --after`、`draft rm`、`draft undo`、`draft init --import` 和 `draft build` 完成起草与改稿。

## 基本用法

```bash
draft guide                                             # 输出 Agent 操作手册
draft init notes.md --mode outline --goal "写清问题 P"   # 已有文件局部改稿可加 --import
draft ban "不写黑话与宽泛词" --word "可观测" --word "底座"

draft add -r "给出结构性缺口主句" <<'EOF'
1. **结构性缺口**：这种缺口源于现有方案的隐含假设 A，但 A 在条件 Y 下是结构性失效的。
EOF

draft log            # 只看 id、字数和 reason 骨架
draft log 1          # 只看 #1 的 reason 和正文
draft log --full     # 看全部块的 reason 和正文
draft add --after 1 -r "在 #1 后补一条说明" "具体展开说明。"
draft edit 1 -r "修改主句理由" "修改后的正文"
draft rm 1
draft undo
draft build          # 导出纯 Markdown 到目标文件并结束活跃状态
draft close          # 将中断废弃的草稿移出进行中列表

# 同目录多 Agent 并行写不同文件时，用 -f 显式指定目标（放子命令前后均可）
draft -f notes.md add -r "补充边界说明" "具体边界说明。"
```

## 状态目录与并发安全

草稿状态默认保存在 `~/.cache/draft/`（可通过环境变量 `DRAFT_HOME` 覆盖），不会在项目目录里生成隐藏文件夹或临时 `.md`。不同目录的索引按目录哈希分文件存储，读写均带文件锁与原子替换；同一目录存在多个进行中草稿时，未带 `-f` 的写读命令会自动拦截并提示指定目标文件。

## 开发与安装

```bash
uv run pytest
uv tool install -e .
```
