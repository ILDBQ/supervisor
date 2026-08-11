"""Verifier — 自动验证验收标准，独立于执行 Agent"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class VerificationResult:
    """验证结果"""
    criterion: str
    status: str  # PASSED | FAILED | SKIPPED
    evidence: str = ""
    method: str = ""

    def to_dict(self) -> dict:
        return {
            "criterion": self.criterion,
            "status": self.status,
            "evidence": self.evidence[:100],
            "method": self.method,
        }


@dataclass
class VerifierReport:
    """验证报告"""
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    results: list[VerificationResult] = field(default_factory=list)
    overall: str = "PASSED"  # PASSED | FAILED

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "failed": self.failed,
            "skipped": self.skipped,
            "overall": self.overall,
            "results": [r.to_dict() for r in self.results],
        }


class Verifier:
    """验证器 — 检查验收标准是否满足"""

    # 内置验证方法
    METHODS = {
        "file_exists": "检查文件是否存在",
        "file_not_empty": "检查文件非空",
        "test_passed": "检查测试是否通过",
        "no_errors": "检查输出无错误",
        "scope_check": "检查修改未越界",
    }

    def verify(
        self,
        criteria: list[str],
        stdout: str = "",
        stderr: str = "",
        files_modified: list[str] | None = None,
        workspace_dir: str = "",
    ) -> VerifierReport:
        """验证一组验收标准"""
        results = []
        files_modified = files_modified or []

        for criterion in criteria:
            result = self._check_criterion(
                criterion, stdout, stderr, files_modified, workspace_dir
            )
            results.append(result)

        passed = sum(1 for r in results if r.status == "PASSED")
        failed = sum(1 for r in results if r.status == "FAILED")
        overall = "PASSED" if failed == 0 else "FAILED"

        return VerifierReport(
            passed=passed,
            failed=failed,
            skipped=len(criteria) - passed - failed,
            results=results,
            overall=overall,
        )

    def _check_criterion(
        self,
        criterion: str,
        stdout: str,
        stderr: str,
        files_modified: list[str],
        workspace_dir: str,
    ) -> VerificationResult:
        """检查单个验收标准"""
        criterion_lower = criterion.lower()

        # 规则 1: 检查文件是否存在
        if "文件存在" in criterion or "file exists" in criterion_lower:
            pattern = r"文件存在\s*[:：]?\s*(\S+)" if "文件存在" in criterion else r"file exists\s*[:：]?\s*(\S+)"
            m = re.search(pattern, criterion)
            if m:
                fpath = m.group(1)
                if not os.path.isabs(fpath):
                    fpath = os.path.join(workspace_dir, fpath)
                exists = os.path.exists(fpath)
                return VerificationResult(
                    criterion=criterion,
                    status="PASSED" if exists else "FAILED",
                    evidence=f"文件 {'存在' if exists else '不存在'}: {fpath}",
                    method="file_exists",
                )

        # 规则 2: 检查测试通过
        if "测试通过" in criterion or "test passed" in criterion_lower or "test" in criterion_lower:
            # 检查 stdout 中是否有测试失败
            has_failure = any(kw in stdout.lower() for kw in ["failed", "failure", "error", "traceback"])
            has_pytest_fail = "FAILED" in stdout
            test_passed = not (has_failure or has_pytest_fail)
            return VerificationResult(
                criterion=criterion,
                status="PASSED" if test_passed else "FAILED",
                evidence=f"输出中 {'有' if has_failure else '无'} 测试失败标记",
                method="test_passed",
            )

        # 规则 3: 检查输出无错误
        if "无错误" in criterion or "no error" in criterion_lower:
            has_error = bool(stderr) or any(kw in stdout.lower() for kw in ["error", "exception", "traceback"])
            return VerificationResult(
                criterion=criterion,
                status="PASSED" if not has_error else "FAILED",
                evidence=f"stderr: {stderr[:100] if stderr else '空'}",
                method="no_errors",
            )

        # 规则 4: 检查文件非空
        if "非空" in criterion or "not empty" in criterion_lower or "文件已创建" in criterion:
            has_files = len(files_modified) > 0
            return VerificationResult(
                criterion=criterion,
                status="PASSED" if has_files else "FAILED",
                evidence=f"修改了 {len(files_modified)} 个文件",
                method="file_not_empty",
            )

        # 规则 5: 检查修改未越界
        if "越界" in criterion or "scope" in criterion_lower or "未越界" in criterion:
            # 检查所有修改的文件是否在工作区内
            all_in_scope = all(
                f.startswith(workspace_dir) if workspace_dir else True
                for f in files_modified
            )
            return VerificationResult(
                criterion=criterion,
                status="PASSED" if all_in_scope else "FAILED",
                evidence=f"文件修改范围: {'全部在' if all_in_scope else '部分超出'}工作区",
                method="scope_check",
            )

        # 默认: 无法验证，标记为 SKIPPED
        return VerificationResult(
            criterion=criterion,
            status="SKIPPED",
            evidence=f"无法自动验证: {criterion}",
            method="unknown",
        )