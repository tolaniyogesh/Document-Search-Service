import os
import pytest

os.environ.setdefault("JWT_SECRET", "test-secret-value-that-is-at-least-32-characters-long")

from app.core.security import is_valid_tenant_id, is_valid_doc_id, sanitize_log_value


class TestTenantIdValidation:
    def test_valid_simple(self):
        assert is_valid_tenant_id("acme-corp")

    def test_valid_with_underscores(self):
        assert is_valid_tenant_id("acme_corp_v2")

    def test_valid_alphanumeric(self):
        assert is_valid_tenant_id("tenant123")

    def test_rejects_uppercase(self):
        assert not is_valid_tenant_id("Acme-Corp")

    def test_rejects_path_traversal(self):
        assert not is_valid_tenant_id("../etc/passwd")

    def test_rejects_wildcard(self):
        assert not is_valid_tenant_id("tenant*")

    def test_rejects_spaces(self):
        assert not is_valid_tenant_id("tenant id")

    def test_rejects_empty(self):
        assert not is_valid_tenant_id("")

    def test_rejects_single_char(self):
        assert not is_valid_tenant_id("a")

    def test_rejects_too_long(self):
        assert not is_valid_tenant_id("a" * 63)

    def test_rejects_leading_hyphen(self):
        assert not is_valid_tenant_id("-tenant")

    def test_rejects_dot(self):
        assert not is_valid_tenant_id("tenant.id")

    def test_rejects_null_byte(self):
        assert not is_valid_tenant_id("tenant\x00id")


class TestDocIdValidation:
    def test_valid_uuid_v4(self):
        assert is_valid_doc_id("550e8400-e29b-41d4-a716-446655440000")

    def test_rejects_empty(self):
        assert not is_valid_doc_id("")

    def test_rejects_path_traversal(self):
        assert not is_valid_doc_id("../../../etc/shadow")

    def test_rejects_arbitrary_string(self):
        assert not is_valid_doc_id("some-random-string")

    def test_rejects_uuid_v1(self):
        # v1 UUID — third group starts with 1, not 4
        assert not is_valid_doc_id("550e8400-e29b-11d4-a716-446655440000")


class TestSanitizeLogValue:
    def test_short_value_unchanged(self):
        assert sanitize_log_value("hello") == "hello"

    def test_long_value_truncated(self):
        long_val = "a" * 200
        result = sanitize_log_value(long_val, max_length=100)
        assert len(result) < 200
        assert result.endswith("…[truncated]")

    def test_exactly_max_length_unchanged(self):
        val = "a" * 100
        assert sanitize_log_value(val, max_length=100) == val
