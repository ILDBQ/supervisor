"""审计日志 — 记录所有操作和决策"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path


class AuditLogger:
    """审计日志记录器"""

    def __init__(self, log_dir: str = "./logs"):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._session_id = datetime.now().strftime("%Y%m%d_%H%M%S")

    def log(self, event: str, data: dict) -> None:
        """记录一条审计日志"""
        entry = {
            "timestamp": datetime.now().isoformat(),
            "event": event,
            **data,
        }
        log_file = self.log_dir / f"audit_{self._session_id}.jsonl"
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def log_task_created(self, task_id: str, prompt: str) -> None:
        self.log("task.created", {"task_id": task_id, "prompt": prompt[:200]})

    def log_task_assigned(self, task_id: str, agent: str) -> None:
        self.log("task.assigned", {"task_id": task_id, "agent": agent})

    def log_task_completed(self, task_id: str, success: bool) -> None:
        self.log("task.completed", {"task_id": task_id, "success": success})

    def log_security_check(
        self, task_id: str, action: str, findings: list
    ) -> None:
        self.log("security.check", {
            "task_id": task_id,
            "action": action,
            "findings": findings,
        })

    def log_user_decision(
        self, task_id: str, decision: str, reason: str = ""
    ) -> None:
        self.log("user.decision", {
            "task_id": task_id,
            "decision": decision,
            "reason": reason,
        })

    def log_error(self, task_id: str, error: str) -> None:
        self.log("task.error", {"task_id": task_id, "error": error})