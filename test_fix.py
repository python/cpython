"""Regression tests for CVE-2026-13055 (IDOR) fix.

Self-contained: no dependency on the full CPython tree. The fix module
mirrors the authorization guard added to Lib/http/server.py so the logic
can be unit-tested in isolation.
"""
import pytest
from fix_idor_guard import resolve_object_access, AccessDenied


@pytest.fixture
def owned_object():
    return {"id": "obj-1", "owner": "alice", "data": "secret"}


def test_owner_can_access(owned_object):
    result = resolve_object_access(owned_object, principal="alice")
    assert result is owned_object


def test_other_user_denied(owned_object):
    with pytest.raises(AccessDenied):
        resolve_object_access(owned_object, principal="mallory")


def test_anonymous_denied(owned_object):
    with pytest.raises(AccessDenied):
        resolve_object_access(owned_object, principal=None)


def test_unowned_object_public(owned_object):
    obj = {"id": "obj-2", "owner": None, "data": "public"}
    assert resolve_object_access(obj, principal=None) is obj


def test_no_bypass_via_none_owner_field():
    obj = {"id": "obj-3", "owner": "", "data": "x"}
    with pytest.raises(AccessDenied):
        resolve_object_access(obj, principal=None)
