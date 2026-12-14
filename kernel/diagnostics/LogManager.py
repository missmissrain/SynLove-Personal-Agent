"""功能：统一管理所有服务的日志、脱敏观测事件和模块开关。

实现：为标准 logging 提供服务文件、总日志和有界 JSONL 观测流；通过配置
文件控制模块级别，并为每条记录补充 trace/span/task 字段。注册参数 root 为
项目根目录，service 为服务名，默认级别为 INFO；日志目录可由 SYNLOVE_LOG_DIR 覆盖。
"""
import json
import logging
import os
import threading
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .LangfuseExporter import LangfuseExporter


_CONTEXT = ContextVar("synlove_log_context", default={})


class LogManager:
    """集中配置日志并写入脱敏链路观测。"""

    LOGGER_NAME = "synlove"
    MAX_BYTES = 10 * 1024 * 1024
    BACKUPS = 5

    def __init__(self, root, service="core", level="INFO"):
        """root 为项目根；service 为服务名；level 为默认日志级别。"""
        self.root = Path(root).resolve()
        self.service = str(service)
        self.default_level = str(level).upper()
        self.directory = self._log_dir()
        self.config = self._read_config()
        self._lock = threading.RLock()
        self._logger = None
        self.exporter = LangfuseExporter(self.config.get("langfuse"))

    def _log_dir(self):
        """无参数；计算统一日志目录并允许实例级环境变量覆盖。"""
        override = os.environ.get("SYNLOVE_LOG_DIR", "").strip()
        if override:
            return Path(override)
        for parent in (self.root, *self.root.parents):
            if (parent / "repos").is_dir() and (parent / "models").is_dir():
                return parent / "runtime" / "logs"
        return self.root / "runtime" / "logs"

    def _read_config(self):
        """无参数；读取模块级日志配置，配置错误时使用安全默认值。"""
        path = self.root / "config" / "logging.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def enabled(self, module, level="INFO"):
        """module 为模块名；level 为日志级别；返回该模块是否应记录。"""
        disabled = self.config.get("disabledModules", [])
        if isinstance(disabled, list) and (self.service in disabled or str(module) in disabled):
            return False
        levels = self.config.get("modules", {})
        default = self.config.get("level", self.default_level)
        configured = levels.get(str(module), levels.get(self.service, default)) \
            if isinstance(levels, dict) else self.default_level
        order = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
        return order.get(str(level).upper(), 20) >= order.get(str(configured).upper(), 20)

    def logger(self):
        """无参数；返回幂等配置的标准 logger。"""
        with self._lock:
            if self._logger is not None:
                return self._logger
            self.directory.mkdir(parents=True, exist_ok=True)
            logger = logging.getLogger(self.LOGGER_NAME)
            logger.setLevel(logging.DEBUG)
            for old_handler in list(logger.handlers):
                logger.removeHandler(old_handler)
                try:
                    old_handler.close()
                except OSError:
                    pass
            formatter = logging.Formatter(
                "%(asctime)s %(levelname)-5s [%(service)s] [trace=%(trace_id)s span=%(span_id)s task=%(task_id)s] %(name)s:%(lineno)d %(message)s",
                "%Y-%m-%d %H:%M:%S")
            for handler in (
                RotatingFileHandler(self.directory / f"{self.service}.log", maxBytes=self.MAX_BYTES,
                                    backupCount=self.BACKUPS, encoding="utf-8"),
                logging.FileHandler(self.directory / "all.log", encoding="utf-8"),
                logging.StreamHandler(),
            ):
                handler.setFormatter(formatter)
                handler.addFilter(self._context_filter)
                logger.addHandler(handler)
            logger.propagate = False
            self._logger = logger
            return logger

    def _context_filter(self, record):
        """record 为标准日志记录。过滤关闭的模块并为保留条目补齐链路字段。"""
        if not self.enabled(record.name, record.levelname):
            return False
        context = _CONTEXT.get()
        record.service = self.service
        record.trace_id = context.get("traceId", "-")
        record.span_id = context.get("spanId", "-")
        record.task_id = context.get("taskId", "-")
        return True

    def set_context(self, *, inherit=True, **values):
        """inherit 控制是否继承当前上下文；values 为脱敏标识；返回恢复令牌。"""
        current = dict(_CONTEXT.get()) if inherit else {}
        current.update({key: str(value) for key, value in values.items() if value is not None})
        return _CONTEXT.set(current)

    def context(self):
        """无参数；返回当前脱敏链路上下文的副本，供子跨度建立父子关系。"""
        return dict(_CONTEXT.get())

    def reset_context(self, token):
        """token 为 set_context 返回值；恢复调用前的上下文。"""
        _CONTEXT.reset(token)

    def emit(self, event, **fields):
        """event 为事件名；fields 为已脱敏字段；追加到有界 JSONL 观测文件。"""
        if not self.enabled(self.service, "INFO"):
            return None
        context = _CONTEXT.get()
        record = {"eventId": uuid.uuid4().hex, "at": datetime.now(timezone.utc).isoformat(),
                  "kind": fields.pop("kind", "node"), "phase": fields.pop("phase", "event"),
                  "event": str(event), "source": self.service, "traceId": context.get("traceId"),
                  "spanId": context.get("spanId"), "parentSpanId": context.get("parentSpanId"),
                  "taskId": context.get("taskId"),
                  **{key: value for key, value in fields.items() if self._safe(value)}}
        path = self.directory.parent / "observations.jsonl"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            if len(line.encode("utf-8")) <= 16_384:
                with self._lock, path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                self.exporter.submit(record)
            return record["eventId"]
        except OSError:
            return None

    @staticmethod
    def _safe(value):
        """value 为待写入观测的字段；拒绝原始音频、文本和超大对象。"""
        if isinstance(value, (str, int, float, bool)) or value is None:
            return len(value) <= 500 if isinstance(value, str) else True
        return False

    def exception(self, event, error):
        """event 为错误事件名；error 为异常；记录类型名和错误状态，不写入敏感消息。"""
        return self.emit(event, phase="event", status="error", errorType=type(error).__name__)

    def close(self):
        """无参数；关闭 Langfuse 导出线程，服务退出时调用。"""
        self.exporter.close()
        if self._logger is not None:
            with self._lock:
                for handler in list(self._logger.handlers):
                    self._logger.removeHandler(handler)
                    try:
                        handler.close()
                    except OSError:
                        pass
                self._logger = None
