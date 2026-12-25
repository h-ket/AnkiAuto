"""Shared presentation labels and deterministic card-quality limits."""

from __future__ import annotations

KIND_LABELS = {
    "def": "定义",
    "cond": "条件",
    "step": "推导",
    "trap": "反例 / 易错",
    "calc": "算例",
    "quote": "原文填空",
    "point": "要点简答",
    "distinguish": "易混辨析",
    "time": "时间线",
    "vocab": "词汇",
    "apply": "变式出题",
}

IMPORTANCE_LABELS = {"core": "核心必背", "important": "重要理解"}

# Politics quote limits (normalized text length for the restored sentence/answer).
QUOTE_MIN_CHARS = 8
QUOTE_MAX_CHARS = 120
QUOTE_ANSWER_MAX_CHARS = 20
QUOTE_FOCUS_MIN_CHARS = 2
QUOTE_FOCUS_MAX_CHARS = 12

# Politics point limits.
POINT_MAX_ITEMS = 5
POINT_ITEM_MAX_CHARS = 70
POINT_MULTI_MAX_CHARS = 180
POINT_SINGLE_MAX_CHARS = 100

# Other profiles.
STEM_BACK_MAX_CHARS = 40
VOCAB_MEANING_MAX_CHARS = 15
