"""功能：提供全链路 trace/span 生命周期和阶段事件。

实现：使用 LogManager 写入 start/end/event 记录，自动传播 traceId、父子 span 和
任务标识。注册参数 manager 为 LogManager，name 为脱敏阶段名，kind 默认 node。
"""
import time
import uuid


class TraceSpan:
    """可嵌套的链路跨度，异常退出时自动记录 error。"""

    def __init__(self, manager, name, kind="node", trace_id=None, task_id=None):
        """manager 为日志管理器；name 为阶段名；kind 为观测类型；可选 trace/task 标识。"""
        self.manager = manager
        self.name = str(name)
        self.kind = str(kind)
        self.trace_id = trace_id
        self.span_id = uuid.uuid4().hex[:16]
        self.task_id = task_id
        self.parent_span_id = None
        self.started = None
        self.token = None

    def __enter__(self):
        """无参数；写入跨度开始事件并建立当前日志上下文。"""
        context = self.manager.context()
        current_trace = context.get("traceId")
        self.trace_id = self.trace_id or current_trace or uuid.uuid4().hex
        same_trace = self.trace_id == current_trace
        self.parent_span_id = context.get("spanId") if same_trace else None
        self.task_id = self.task_id if self.task_id is not None else (context.get("taskId") if same_trace else None)
        self.started = time.monotonic()
        self.token = self.manager.set_context(traceId=self.trace_id, spanId=self.span_id,
                                              parentSpanId=self.parent_span_id, taskId=self.task_id,
                                              inherit=False)
        self.manager.emit(self.name, kind=self.kind, phase="start", name=self.name)
        return self

    def mark(self, event, **fields):
        """event 为阶段事件；fields 为脱敏指标；写入当前跨度的 event。"""
        self.manager.emit(event, kind=self.kind, phase="event", name=self.name, **fields)

    def __exit__(self, error_type, error, traceback):
        """error_type/error/traceback 为异常信息；写入结束事件并恢复父上下文。"""
        duration = round((time.monotonic() - self.started) * 1000, 3)
        status = "error" if error is not None else "ok"
        fields = {"name": self.name, "durationMs": duration, "status": status}
        if error is not None:
            fields["errorType"] = type(error).__name__
        try:
            self.manager.emit(self.name, kind=self.kind, phase="end", **fields)
        finally:
            if self.token is not None:
                self.manager.reset_context(self.token)
        return False
