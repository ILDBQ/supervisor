"""诊断自愈引擎 — 错误分类、根因分析、自动修复策略"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ErrorCategory(str, Enum):
    TIMEOUT = "timeout"
    RATE_LIMIT = "rate_limit"
    TOOL_NOT_FOUND = "tool_not_found"
    MODEL_UNAVAILABLE = "model_unavailable"
    CONTEXT_OVERFLOW = "context_overflow"
    OUTPUT_TRUNCATED = "output_truncated"
    PERMISSION_ERROR = "permission_error"
    NETWORK_ERROR = "network_error"
    INPUT_ERROR = "input_error"
    UNKNOWN = "unknown"


class RemedyLevel(str, Enum):
    L1_RETRY = "L1: retry"
    L2_ADJUST = "L2: adjust"
    L3_REPROMPT = "L3: reprompt"
    L4_ESCALATE = "L4: escalate"
    L5_USER = "L5: user"


@dataclass
class Diagnosis:
    category: ErrorCategory
    confidence: float
    error_text: str
    suggestion: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class Remedy:
    level: RemedyLevel
    description: str
    params: dict[str, Any] = field(default_factory=dict)
    diagnosis: Diagnosis | None = None


@dataclass
class RepairHistory:
    task_id: str
    attempts: list[dict] = field(default_factory=list)
    consecutive_failures: int = 0

    def record_attempt(self, level: RemedyLevel, result: bool, detail: str) -> None:
        self.attempts.append({
            "level": level.value,
            "result": "OK" if result else "FAIL",
            "detail": detail,
        })
        if not result:
            self.consecutive_failures += 1
        else:
            self.consecutive_failures = 0

    @property
    def tried_levels(self) -> set[str]:
        return {a["level"] for a in self.attempts}

    def has_tried(self, level: RemedyLevel) -> bool:
        return level.value in self.tried_levels


class DiagnosisEngine:

    ERROR_PATTERNS: list[tuple[str, ErrorCategory, str, float]] = [
        ("model.*(not found|unavailable|not supported|does not exist)",
         ErrorCategory.MODEL_UNAVAILABLE, "model unavailable or quota exceeded", 0.9),
        ("no provider|quota exceeded|insufficient_quota",
         ErrorCategory.MODEL_UNAVAILABLE, "model quota exceeded", 0.85),
        ("rate limit|too many requests|429",
         ErrorCategory.RATE_LIMIT, "API rate limited, retry after delay", 0.95),
        ("context length|context overflow|context limit|context too long|"
         "max tokens|token limit|token exceed",
         ErrorCategory.CONTEXT_OVERFLOW, "context too long, shorten prompt", 0.85),
        ("permission denied|access denied|eacces|"
         "not allowed|unauthorized|forbidden",
         ErrorCategory.PERMISSION_ERROR, "permission denied, check access", 0.9),
        ("connection refused|connection reset|connection timeout|connection closed|"
         "network error|econnrefused|econnreset|dns lookup",
         ErrorCategory.NETWORK_ERROR, "network error, check connection", 0.85),
        ("timed out|timeout",
         ErrorCategory.TIMEOUT, "task timed out, may need more time", 0.9),
        ("killed|sigkill|sigterm",
         ErrorCategory.TIMEOUT, "process was killed", 0.7),
        ("command not found|no such file|is not recognized|cannot find",
         ErrorCategory.TOOL_NOT_FOUND, "tool or file not found", 0.85),
        ("not found",
         ErrorCategory.TOOL_NOT_FOUND, "file or resource not found", 0.6),
        ("unexpected argument|error:.*found|usage:|invalid option|parse error",
         ErrorCategory.INPUT_ERROR, "command argument error, check syntax", 0.8),
        ("output truncat|response too long|incomplete",
         ErrorCategory.OUTPUT_TRUNCATED, "output truncated, request in parts", 0.7),
    ]

    def __init__(self):
        self._histories: dict[str, RepairHistory] = {}
        self._compiled: list[tuple[re.Pattern, ErrorCategory, str, float]] = [
            (re.compile(pattern, re.IGNORECASE), cat, sug, conf)
            for pattern, cat, sug, conf in self.ERROR_PATTERNS
        ]

    def diagnose(self, task_id: str, error: str) -> Diagnosis:
        error_text = error or ""
        for pattern, category, suggestion, confidence in self._compiled:
            if pattern.search(error_text):
                return Diagnosis(
                    category=category,
                    confidence=confidence,
                    error_text=error_text[:200],
                    suggestion=suggestion,
                )
        return Diagnosis(
            category=ErrorCategory.UNKNOWN,
            confidence=0.3,
            error_text=error_text[:200],
            suggestion="unrecognized error, manual check needed",
        )

    def propose_remedy(self, diagnosis: Diagnosis, history: RepairHistory) -> Remedy:
        category = diagnosis.category

        if history.consecutive_failures >= 3:
            return Remedy(
                level=RemedyLevel.L5_USER,
                description=f"failed {history.consecutive_failures} times, need user help",
                diagnosis=diagnosis,
            )

        if category == ErrorCategory.TIMEOUT:
            if not history.has_tried(RemedyLevel.L1_RETRY):
                return Remedy(RemedyLevel.L1_RETRY, "simple retry", {"delay": 0}, diagnosis)
            if not history.has_tried(RemedyLevel.L2_ADJUST):
                return Remedy(RemedyLevel.L2_ADJUST, "increase timeout", {"timeout_increase": 120}, diagnosis)
            return Remedy(RemedyLevel.L3_REPROMPT, "split task, reduce scope",
                          {"shorten_prompt": True}, diagnosis)

        elif category == ErrorCategory.RATE_LIMIT:
            if not history.has_tried(RemedyLevel.L1_RETRY):
                return Remedy(RemedyLevel.L1_RETRY, "retry with delay", {"delay": 5}, diagnosis)
            if not history.has_tried(RemedyLevel.L2_ADJUST):
                return Remedy(RemedyLevel.L2_ADJUST, "increase wait time", {"delay": 30}, diagnosis)
            return Remedy(RemedyLevel.L4_ESCALATE, "switch to another tool",
                          {"switch_tool": True}, diagnosis)

        elif category == ErrorCategory.TOOL_NOT_FOUND:
            return Remedy(RemedyLevel.L4_ESCALATE, "switch to available tool",
                          {"switch_tool": True}, diagnosis)

        elif category == ErrorCategory.MODEL_UNAVAILABLE:
            if not history.has_tried(RemedyLevel.L2_ADJUST):
                return Remedy(RemedyLevel.L2_ADJUST, "retry, model may be loading",
                              {"delay": 10}, diagnosis)
            return Remedy(RemedyLevel.L4_ESCALATE, "switch tool to avoid model issue",
                          {"switch_tool": True}, diagnosis)

        elif category == ErrorCategory.CONTEXT_OVERFLOW:
            if not history.has_tried(RemedyLevel.L3_REPROMPT):
                return Remedy(RemedyLevel.L3_REPROMPT, "shorten prompt",
                              {"shorten_prompt": True}, diagnosis)
            return Remedy(RemedyLevel.L4_ESCALATE, "switch tool, may support larger context",
                          {"switch_tool": True}, diagnosis)

        elif category == ErrorCategory.PERMISSION_ERROR:
            return Remedy(RemedyLevel.L5_USER, "need user authorization",
                          {"need_user_approval": True}, diagnosis)

        elif category == ErrorCategory.NETWORK_ERROR:
            if not history.has_tried(RemedyLevel.L1_RETRY):
                return Remedy(RemedyLevel.L1_RETRY, "retry", {"delay": 3}, diagnosis)
            return Remedy(RemedyLevel.L5_USER, "network still down, check connection",
                          {}, diagnosis)

        elif category == ErrorCategory.INPUT_ERROR:
            if not history.has_tried(RemedyLevel.L3_REPROMPT):
                return Remedy(RemedyLevel.L3_REPROMPT, "rephrase prompt",
                              {"rephrase_prompt": True}, diagnosis)
            return Remedy(RemedyLevel.L5_USER, "cannot fix input format, please adjust manually",
                          {}, diagnosis)

        else:
            if not history.has_tried(RemedyLevel.L1_RETRY):
                return Remedy(RemedyLevel.L1_RETRY, "simple retry", {}, diagnosis)
            if not history.has_tried(RemedyLevel.L2_ADJUST):
                return Remedy(RemedyLevel.L2_ADJUST, "adjust params", {}, diagnosis)
            if not history.has_tried(RemedyLevel.L3_REPROMPT):
                return Remedy(RemedyLevel.L3_REPROMPT, "rephrase prompt", {}, diagnosis)
            if not history.has_tried(RemedyLevel.L4_ESCALATE):
                return Remedy(RemedyLevel.L4_ESCALATE, "escalate to other tool", {}, diagnosis)
            return Remedy(RemedyLevel.L5_USER, "all auto-fixes failed, need user help",
                          {}, diagnosis)

    def get_history(self, task_id: str) -> RepairHistory:
        if task_id not in self._histories:
            self._histories[task_id] = RepairHistory(task_id=task_id)
        return self._histories[task_id]

    def record_result(
        self, task_id: str, level: RemedyLevel, success: bool, detail: str
    ) -> None:
        history = self.get_history(task_id)
        history.record_attempt(level, success, detail)

    def generate_new_prompt(self, original_prompt: str, remedy: Remedy) -> str:
        if remedy.params.get("shorten_prompt"):
            max_len = int(len(original_prompt) * 0.7)
            return original_prompt[:max_len] + "\n(shortened version, do step by step)"
        if remedy.params.get("rephrase_prompt"):
            return f"Please redo the following task, mind the format:\n\n{original_prompt}"
        return original_prompt

    def get_retry_delay(self, remedy: Remedy) -> float:
        return remedy.params.get("delay", 0)

    def get_timeout_adjustment(self, remedy: Remedy) -> int:
        return remedy.params.get("timeout_increase", 0)