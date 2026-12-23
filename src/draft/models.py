"""Data models and mode presets for draft sessions."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ModeConfig:
    name: str
    max_sentences: int
    max_sentence_chars_zh: int
    max_sentence_chars_en: int


MODES: dict[str, ModeConfig] = {
    "prose": ModeConfig(
        name="prose",
        max_sentences=3,
        max_sentence_chars_zh=75,
        max_sentence_chars_en=260,
    ),
    "outline": ModeConfig(
        name="outline",
        max_sentences=2,
        max_sentence_chars_zh=70,
        max_sentence_chars_en=220,
    ),
    "rebuttal": ModeConfig(
        name="rebuttal",
        max_sentences=3,
        max_sentence_chars_zh=80,
        max_sentence_chars_en=280,
    ),
}


@dataclass
class BanRule:
    note: str
    words: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BanRule:
        words = [str(w) for w in data.get("words", []) if str(w)]
        return cls(note=str(data["note"]), words=words)


@dataclass
class Block:
    id: int
    reason: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Block:
        return cls(
            id=int(data["id"]),
            reason=str(data["reason"]),
            text=str(data["text"]),
        )


@dataclass
class Session:
    target: str
    mode: str = "prose"
    goal: str = ""
    next_id: int = 1
    bans: list[BanRule] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        return {
            "next_id": self.next_id,
            "bans": [b.to_dict() for b in self.bans],
            "blocks": [blk.to_dict() for blk in self.blocks],
        }

    def push_history(self, max_depth: int = 50) -> None:
        self.history.append(self.snapshot())
        if len(self.history) > max_depth:
            self.history = self.history[-max_depth:]

    def restore_last(self) -> bool:
        if not self.history:
            return False
        snap = self.history.pop()
        self.next_id = int(snap["next_id"])
        self.bans = [BanRule.from_dict(b) for b in snap["bans"]]
        self.blocks = [Block.from_dict(blk) for blk in snap["blocks"]]
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "mode": self.mode,
            "goal": self.goal,
            "next_id": self.next_id,
            "bans": [b.to_dict() for b in self.bans],
            "blocks": [blk.to_dict() for blk in self.blocks],
            "history": self.history,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Session:
        return cls(
            target=str(data["target"]),
            mode=str(data.get("mode", "prose")),
            goal=str(data.get("goal", "")),
            next_id=int(data.get("next_id", 1)),
            bans=[BanRule.from_dict(b) for b in data.get("bans", [])],
            blocks=[Block.from_dict(blk) for blk in data.get("blocks", [])],
            history=list(data.get("history", [])),
        )
