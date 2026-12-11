"""生成共享检索使用的 data/faq.md，或核对原始交付稿及生成结果。"""

import argparse
from pathlib import Path

from contexts.sales_assistant.infrastructure.faq_corpus import PUBLISHED_FAQ, STUDENT_SOURCE, render_sales_faq


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=STUDENT_SOURCE, help="学生交付稿，可含场景题附录")
    parser.add_argument("--check", action="store_true", help="校验 data/faq.md 是否与审核版本一致")
    args = parser.parse_args()
    try:
        content = render_sales_faq(args.source)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    if args.check:
        if not PUBLISHED_FAQ.exists() or PUBLISHED_FAQ.read_text(encoding="utf-8-sig") != content:
            parser.exit(1, "data/faq.md 与审核版本不一致，请重新生成。\n")
        print("学生原稿和 FAQ 发布文件校验通过。")
    else:
        PUBLISHED_FAQ.write_text(content, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
