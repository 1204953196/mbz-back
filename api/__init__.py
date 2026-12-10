"""api —— 薄 REST 入口层（组长维护）。

只做：解析请求、校验 schema、调 application、序列化响应。
禁止直接碰 DB、直接调 LLM。
"""
