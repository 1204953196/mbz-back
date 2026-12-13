"""本地联调每日出题次数开关。写入被 Git 忽略的 .local-limits.json，修改后立即生效。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / ".local-limits.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--practice", type=int, help="自主练习每日上限")
    parser.add_argument("--exam", type=int, help="章节考试每日上限")
    parser.add_argument("--show", action="store_true", help="查看当前覆盖值")
    parser.add_argument("--reset", action="store_true", help="删除覆盖，恢复代码默认值")
    args = parser.parse_args(argv)

    if args.reset:
        FILE.unlink(missing_ok=True)
        print("已恢复默认上限：练习 2 次/天，考试 1 次/天")
        return 0

    current = {}
    if FILE.is_file():
        try:
            current = json.loads(FILE.read_text(encoding="utf-8"))
        except ValueError:
            current = {}
    if args.practice is not None:
        current["practice"] = args.practice
    if args.exam is not None:
        current["chapter_exam"] = args.exam
    if args.practice is not None or args.exam is not None:
        FILE.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        "当前覆盖：",
        "练习", current.get("practice", "默认 2"),
        "考试", current.get("chapter_exam", "默认 1"),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
