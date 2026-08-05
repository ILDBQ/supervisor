"""测试诊断自愈引擎"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from core.diagnosis import (
    DiagnosisEngine, ErrorCategory, RemedyLevel,
    Diagnosis, Remedy, RepairHistory,
)


class TestErrorClassification:
    def setup_method(self):
        self.engine = DiagnosisEngine()

    def test_timeout(self):
        d = self.engine.diagnose("t1", "Task timed out after 300 seconds")
        assert d.category == ErrorCategory.TIMEOUT
        assert d.confidence >= 0.8

    def test_rate_limit(self):
        d = self.engine.diagnose("t2", "rate limit exceeded: 429 Too Many Requests")
        assert d.category == ErrorCategory.RATE_LIMIT
        assert d.confidence >= 0.9

    def test_tool_not_found(self):
        d = self.engine.diagnose("t3", "command not found: claude")
        assert d.category == ErrorCategory.TOOL_NOT_FOUND

    def test_model_unavailable(self):
        d = self.engine.diagnose("t4", "model 'gpt-4' not found")
        assert d.category == ErrorCategory.MODEL_UNAVAILABLE

    def test_context_overflow(self):
        d = self.engine.diagnose("t5", "context length exceeded: max 128000 tokens")
        assert d.category == ErrorCategory.CONTEXT_OVERFLOW

    def test_permission_error(self):
        d = self.engine.diagnose("t6", "Permission denied: /etc/shadow")
        assert d.category == ErrorCategory.PERMISSION_ERROR

    def test_network_error(self):
        d = self.engine.diagnose("t7", "Connection refused: api.example.com:443")
        assert d.category == ErrorCategory.NETWORK_ERROR

    def test_input_error(self):
        d = self.engine.diagnose("t8", "error: unexpected argument 'rm' found")
        assert d.category == ErrorCategory.INPUT_ERROR

    def test_unknown_error(self):
        d = self.engine.diagnose("t9", "Something completely unexpected happened")
        assert d.category == ErrorCategory.UNKNOWN
        assert d.confidence < 0.5

    def test_empty_error(self):
        d = self.engine.diagnose("t10", "")
        assert d.category == ErrorCategory.UNKNOWN


class TestRemedyProposal:
    def setup_method(self):
        self.engine = DiagnosisEngine()

    def test_timeout_first_remedy_is_retry(self):
        diagnosis = Diagnosis(ErrorCategory.TIMEOUT, 0.9, "timeout")
        history = RepairHistory("t1")
        remedy = self.engine.propose_remedy(diagnosis, history)
        assert remedy.level == RemedyLevel.L1_RETRY

    def test_rate_limit_retry_with_delay(self):
        diagnosis = Diagnosis(ErrorCategory.RATE_LIMIT, 0.95, "rate limit")
        history = RepairHistory("t2")
        remedy = self.engine.propose_remedy(diagnosis, history)
        assert remedy.level == RemedyLevel.L1_RETRY
        assert remedy.params.get("delay", 0) > 0

    def test_escalate_after_retries(self):
        diagnosis = Diagnosis(ErrorCategory.TIMEOUT, 0.9, "timeout")
        history = RepairHistory("t3")
        # 3 次连续失败
        for _ in range(3):
            history.record_attempt(RemedyLevel.L1_RETRY, False, "timeout")
        remedy = self.engine.propose_remedy(diagnosis, history)
        assert remedy.level == RemedyLevel.L5_USER

    def test_permission_error_escalates_directly(self):
        diagnosis = Diagnosis(ErrorCategory.PERMISSION_ERROR, 0.9, "permission")
        history = RepairHistory("t4")
        remedy = self.engine.propose_remedy(diagnosis, history)
        assert remedy.level == RemedyLevel.L5_USER

    def test_escalate_for_tool_not_found(self):
        diagnosis = Diagnosis(ErrorCategory.TOOL_NOT_FOUND, 0.85, "not found")
        history = RepairHistory("t5")
        remedy = self.engine.propose_remedy(diagnosis, history)
        assert remedy.level == RemedyLevel.L4_ESCALATE


class TestRepairHistory:
    def test_record_attempt(self):
        history = RepairHistory("t1")
        history.record_attempt(RemedyLevel.L1_RETRY, True, "success")
        assert len(history.attempts) == 1
        assert history.attempts[0]["result"] == "OK"

    def test_consecutive_failures(self):
        history = RepairHistory("t2")
        history.record_attempt(RemedyLevel.L1_RETRY, False, "fail")
        assert history.consecutive_failures == 1
        history.record_attempt(RemedyLevel.L1_RETRY, False, "fail")
        assert history.consecutive_failures == 2
        history.record_attempt(RemedyLevel.L1_RETRY, True, "ok")
        assert history.consecutive_failures == 0

    def test_tried_levels(self):
        history = RepairHistory("t3")
        history.record_attempt(RemedyLevel.L1_RETRY, False, "fail")
        history.record_attempt(RemedyLevel.L2_ADJUST, False, "fail")
        assert RemedyLevel.L1_RETRY.value in history.tried_levels
        assert RemedyLevel.L2_ADJUST.value in history.tried_levels


class TestPromptGeneration:
    def setup_method(self):
        self.engine = DiagnosisEngine()

    def test_shorten_prompt(self):
        remedy = Remedy(RemedyLevel.L3_REPROMPT, "缩短", params={"shorten_prompt": True})
        new_prompt = self.engine.generate_new_prompt(
            "这是一个很长的提示词 " * 100, remedy
        )
        assert len(new_prompt) < len("这是一个很长的提示词 " * 100)

    def test_rephrase_prompt(self):
        remedy = Remedy(RemedyLevel.L3_REPROMPT, "重新组织", params={"rephrase_prompt": True})
        new_prompt = self.engine.generate_new_prompt("写代码", remedy)
        assert "写代码" in new_prompt
        # 包含重新组织的引导语（中英文均可）
        assert any(kw in new_prompt for kw in ["重新执行", "Please redo", "redo", "注意", "格式"])

    def test_no_change(self):
        remedy = Remedy(RemedyLevel.L1_RETRY, "直接重试")
        new_prompt = self.engine.generate_new_prompt("写代码", remedy)
        assert new_prompt == "写代码"