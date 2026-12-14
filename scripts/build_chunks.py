"""任务卡要求的根切块脚本：转发到 teaching_assistant 的通用 Markdown 切块 CLI。"""

from contexts.teaching_assistant.infrastructure.build_chunks import main

if __name__ == "__main__":
    raise SystemExit(main())
