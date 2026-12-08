"""Auth and user rules, against the live stack through the Nginx gateway.

Behaviour under test comes from the wireframes (S01, S03, F1), decision D2 and CLAUDE §4,
not from the implementation.
"""

from __future__ import annotations

import pytest

from tests.integration.conftest import Account, add_user, call, login, unique_email

pytestmark = pytest.mark.integration


def test_wrong_password_and_unknown_email_look_identical(admin_a: Account) -> None:
    """S01: one answer for both, so the API cannot be used to find which emails exist."""
    wrong_password = login(admin_a.email, "not-the-password-1")
    unknown_email = login(unique_email("nobody"), "not-the-password-1")
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_temporary_password_must_be_replaced_before_anything_else(admin_a: Account) -> None:
    """F1 / D1: a temporary password only opens the account screens, enforced server-side;
    S03: a wrong current password is refused."""
    _, email, temp = add_user(admin_a, "creator")
    token = login(email, temp).json()["access_token"]

    blocked = call("GET", "/admin/users", token)
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "password_change_required"
    assert call("GET", "/me", token).json()["must_change_password"] is True

    wrong = call(
        "POST",
        "/me/password",
        token,
        json={"current_password": "not-the-temp-pass", "new_password": "a-brand-new-pass-1"},
    )
    assert wrong.status_code == 400
    ok = call(
        "POST",
        "/me/password",
        token,
        json={"current_password": temp, "new_password": "a-brand-new-pass-1"},
    )
    assert ok.status_code == 204
    assert call("GET", "/me", token).json()["must_change_password"] is False
    # Past the forced change, the role rule applies: a creator is not an admin
    assert call("GET", "/admin/users", token).status_code == 403


def test_deactivation_applies_at_once(admin_a: Account) -> None:
    """D2: a token issued before deactivation stops working immediately, not at expiry;
    S01: signing in afterwards gets the same message as wrong details."""
    user_id, email, temp = add_user(admin_a, "viewer")
    token = login(email, temp).json()["access_token"]
    assert call("GET", "/me", token).status_code == 200

    patched = call("PATCH", f"/admin/users/{user_id}", admin_a.token, json={"is_active": False})
    assert patched.status_code == 200

    assert call("GET", "/me", token).status_code == 401
    again = login(email, temp)
    assert again.status_code == 401
    assert again.json() == login(unique_email("nobody"), temp).json()


def test_another_tenants_user_is_not_found(admin_a: Account, admin_b: Account) -> None:
    """CLAUDE §4: a record from another tenant is a 404, not a 403, so it does not leak."""
    victim_id, _, _ = add_user(admin_a, "viewer")
    assert (
        call("PATCH", f"/admin/users/{victim_id}", admin_b.token, json={"name": "x"}).status_code
        == 404
    )
    assert (
        call("POST", f"/admin/users/{victim_id}/reset-password", admin_b.token).status_code == 404
    )
    listed = {u["id"] for u in call("GET", "/admin/users", admin_b.token).json()}
    assert victim_id not in listed and admin_a.user_id not in listed
