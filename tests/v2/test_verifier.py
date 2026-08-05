"""测试 Verifier"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import tempfile
import pytest
from core.v2.verifier import Verifier, VerificationResult, VerifierReport


class TestVerifier:
    @pytest.fixture
    def verifier(self):
        return Verifier()

    def test_test_passed_ok(self, verifier):
        report = verifier.verify(
            criteria=["测试通过"],
            stdout="OK: 3 passed in 0.1s",
        )
        assert report.overall == "PASSED"
        assert report.passed == 1

    def test_test_failed(self, verifier):
        report = verifier.verify(
            criteria=["测试通过"],
            stdout="FAILED: 1 failed in 0.1s",
        )
        assert report.overall == "FAILED"
        assert report.failed == 1

    def test_no_errors_ok(self, verifier):
        report = verifier.verify(
            criteria=["无错误"],
            stdout="hello world",
            stderr="",
        )
        assert report.overall == "PASSED"

    def test_no_errors_failed(self, verifier):
        report = verifier.verify(
            criteria=["无错误"],
            stdout="hello",
            stderr="error: something broke",
        )
        assert report.overall == "FAILED"

    def test_file_not_empty(self, verifier):
        report = verifier.verify(
            criteria=["文件已创建"],
            files_modified=["/tmp/test.py"],
        )
        assert report.overall == "PASSED"

    def test_scope_check(self, verifier):
        report = verifier.verify(
            criteria=["修改未越界"],
            files_modified=["/tmp/workspace/test.py"],
            workspace_dir="/tmp/workspace",
        )
        assert report.overall == "PASSED"

    def test_scope_check_failed(self, verifier):
        report = verifier.verify(
            criteria=["修改未越界"],
            files_modified=["/etc/passwd"],
            workspace_dir="/tmp/workspace",
        )
        assert report.overall == "FAILED"

    def test_multiple_criteria(self, verifier):
        report = verifier.verify(
            criteria=["测试通过", "无错误", "文件已创建"],
            stdout="OK: 3 passed",
            stderr="",
            files_modified=["/tmp/test.py"],
        )
        assert report.overall == "PASSED"
        assert report.passed == 3

    def test_partial_fail(self, verifier):
        report = verifier.verify(
            criteria=["测试通过", "无错误", "修改未越界"],
            stdout="FAILED: 1 failed",
            stderr="",
            files_modified=["/etc/passwd"],
            workspace_dir="/tmp/workspace",
        )
        assert report.overall == "FAILED"
        assert report.failed >= 1

    def test_unknown_criterion(self, verifier):
        report = verifier.verify(
            criteria=["一些无法验证的标准"],
            stdout="",
        )
        assert report.overall == "PASSED"  # SKIPPED 不算 FAILED
        assert report.skipped == 1


class TestVerifierReport:
    def test_to_dict(self):
        report = VerifierReport(
            passed=2, failed=0, skipped=1,
            results=[
                VerificationResult("test", "PASSED", "ok", "test_passed"),
                VerificationResult("error", "PASSED", "clean", "no_errors"),
            ],
            overall="PASSED",
        )
        d = report.to_dict()
        assert d["passed"] == 2
        assert d["overall"] == "PASSED"
        assert len(d["results"]) == 2


class TestVerificationResult:
    def test_to_dict(self):
        r = VerificationResult("测试", "PASSED", "证据", "test_passed")
        d = r.to_dict()
        assert d["criterion"] == "测试"
        assert d["status"] == "PASSED"