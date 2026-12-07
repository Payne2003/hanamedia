"""Thư viện prompt video cho Muse, tổng hợp từ 5 kho GitHub công khai (xem docs/prompt-library.md).

Không prompt nào đã được HanaMedia thử thực tế: mọi mục có `hanamedia_tested = False`. Chỉ đổi khi có kết quả thử thật.
"""

import json
from functools import lru_cache

from runner import paths

THEMES = ("wildlife_documentary", "engineering_documentary", "cinematic", "viral_shorts")
FILES = ("sources", "muse_prompts", "other_models_index", "dedup_report", "master_prompts", "converted_for_muse", "analysis")


def folder():
    return paths.resource_root() / "runner" / "prompt_library_data"


@lru_cache(maxsize=None)
def load(name):
    if name not in FILES:
        raise KeyError(name)
    return json.loads((folder() / f"{name}.json").read_text(encoding="utf-8"))


def masters(theme=None, subtype=None):
    """Master prompt HanaMedia viết theo kiểu đơn giản (câu bối cảnh + «1. … 2. …»), lọc theo chủ đề / kiểu."""
    return [m for m in load("master_prompts")["items"]
            if (theme is None or m["theme"] == theme) and (subtype is None or m["subtype"] == subtype)]


def lessons():
    return load("master_prompts")["lessons"]


def converted(theme=None):
    return [c for c in load("converted_for_muse")["items"] if theme is None or c["theme"] == theme]


def examples(theme=None, muse_only=True, limit=None):
    """Prompt gốc có nguồn. muse_only: chỉ prompt có bằng chứng Muse (có toàn văn); ngược lại thêm chỉ mục model khác (không toàn văn)."""
    items = list(load("muse_prompts")["items"])
    if not muse_only:
        items += load("other_models_index")["items"]
    if theme is not None:
        items = [e for e in items if theme in e["themes"]]
    return items[:limit] if limit else items


def fill(master, **slots):
    """Điền {slot} vào template của master prompt; slot thiếu → KeyError để không gửi prompt dở dang."""
    return master["template"].format(**slots)
