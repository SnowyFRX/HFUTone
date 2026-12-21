"""HFUTone HTTP 路由模块包。

从 web/server.py 逐步拆分业务路由；每个子模块只负责路由分发与参数解析，
通过显式参数接收 handler 与运行时依赖，避免循环导入。
"""
