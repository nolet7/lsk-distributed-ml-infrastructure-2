from services.common.config import ROOT
from services.common.identity import IdentityStore, load_policy
from services.common.rbac import EntitlementError, require_model, require_tool


def test_virtual_key_auth_and_oidc_mapping() -> None:
    policy = load_policy(ROOT / "services" / "common" / "policy.yaml")
    store = IdentityStore(policy)
    principal = store.authenticate_key("Bearer vk-finance-analyst")
    assert principal.groups == ("finance",)
    mapped = store.principal_from_oidc("erin", ["Engineering"], "engineering")
    assert mapped.groups == ("engineering",)
    issued = store.issue_virtual_key(mapped, "vk-erin")
    assert store.authenticate_key("vk-erin").subject == "erin"
    assert issued.business_unit == "engineering"


def test_model_and_tool_entitlements() -> None:
    policy = load_policy(ROOT / "services" / "common" / "policy.yaml")
    store = IdentityStore(policy)
    finance = store.authenticate_key("vk-finance-analyst")
    hr = store.authenticate_key("vk-hr-partner")
    require_model(policy, finance, "mock-chat")
    require_tool(policy, finance, "erp.lookup_invoice")
    try:
        require_model(policy, hr, "mock-large")
        raise AssertionError("hr should not access mock-large")
    except EntitlementError:
        pass
    try:
        require_tool(policy, hr, "erp.lookup_invoice")
        raise AssertionError("hr should not call ERP")
    except EntitlementError:
        pass
