import pytest

from limbo_audit.consistency import audit_numerical_consistency, resolve_artifact_keypath


def test_keypath_consumes_all_steps():
    artifacts = {"m.json": {"vals": [10, 20]}}
    assert resolve_artifact_keypath(artifacts, "m.json:vals[-1]") == (True, 20, "m.json")
    for path in ("...", "vals[-3]", "vals[0", "vals[0]junk", "vals[0]."):
        assert resolve_artifact_keypath(artifacts, "m.json:" + path) == (False, None, "m.json")


@pytest.mark.parametrize("field, invalid", [("pattern", "["), ("scale", "oops"), ("fmt", "{oops}")])
def test_invalid_claim_does_not_abort_audit(field, invalid):
    valid = {"path": "m.json:n", "value": "2"}
    claims = {"bad": {**valid, field: invalid}, "good": valid}
    result = audit_numerical_consistency("", claims, {"m.json": {"n": 2}})
    assert result.verified_claims == 1
    assert len(result.failures) == 1
    assert field in result.failures[0] and "bad" in result.failures[0]
