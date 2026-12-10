"""contexts —— 业务上下文层（每个领域 owner 维护自己的 context）。

四层上下文：sales_assistant / teaching_assistant / learning_analytics / self_practice
二层生产者：exam_paper_generation / exam_grading

依赖规则（import-linter 强制）：
- 四个叶子上下文之间不得互相 import
- exam_paper_generation / exam_grading 只可依赖 shared + self_practice.domain.ports
- 每个 context 的 domain 层不得依赖 infrastructure / interface / application / shared.infrastructure
"""
