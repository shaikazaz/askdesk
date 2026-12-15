"""Role matrix (SPEC A7, CLAUDE.md rule 4): every endpoint, every role, expected status.

`test_every_endpoint_is_in_the_matrix` fails as soon as a new endpoint is added without a
row here. Endpoints are read from the OpenAPI schema, so every endpoint must stay in the
schema (include_in_schema=False is not allowed in this project).

Logged-in roles (member, staff, admin, guest) are checked once login exists (Prompt 3).
Until then only anonymous requests can be made, so only they are tested.
"""

import pytest

ROLES = ("anonymous", "guest", "member", "staff", "admin")
TESTABLE_ROLES = ("anonymous",)  # grows when auth lands

PUBLIC = dict.fromkeys(ROLES, 200)

# (method, path) -> {role: expected status}
MATRIX: dict[tuple[str, str], dict[str, int]] = {
    ("GET", "/health"): PUBLIC,
}

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def api_endpoints(app) -> set[tuple[str, str]]:
    found = set()
    for path, operations in app.openapi()["paths"].items():
        found |= {(m.upper(), path) for m in operations if m in HTTP_METHODS}
    return found


def test_endpoint_discovery_sees_health(app):
    assert ("GET", "/health") in api_endpoints(app)


def test_every_endpoint_is_in_the_matrix(app):
    missing = api_endpoints(app) - set(MATRIX)
    assert not missing, f"add these endpoints to MATRIX: {sorted(missing)}"


def test_matrix_has_no_stale_rows(app):
    stale = set(MATRIX) - api_endpoints(app)
    assert not stale, f"these MATRIX rows have no endpoint: {sorted(stale)}"


def test_every_row_covers_every_role():
    for key, expected in MATRIX.items():
        assert set(expected) == set(ROLES), f"{key} must list all roles"


@pytest.mark.parametrize("role", TESTABLE_ROLES)
@pytest.mark.parametrize(("method", "path"), sorted(MATRIX))
async def test_role_gets_expected_status(client, role, method, path):
    response = await client.request(method, path)
    assert response.status_code == MATRIX[(method, path)][role]


def test_an_unlisted_endpoint_is_caught(app):
    from fastapi import APIRouter

    probe = APIRouter()

    @probe.post("/_probe/{item_id}")
    async def _probe(item_id: int) -> None:
        return None

    app.include_router(probe)
    assert api_endpoints(app) - set(MATRIX) == {("POST", "/_probe/{item_id}")}
