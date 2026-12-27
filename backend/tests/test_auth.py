def test_register_login_and_me(client):
    register = client.post(
        "/api/auth/register",
        json={"email": "a@example.com", "password": "correct-horse", "display_name": "Ada"},
    )
    assert register.status_code == 200
    assert "token" in register.json()
    login = client.post("/api/auth/login", json={"email": "a@example.com", "password": "correct-horse"})
    assert login.status_code == 200
    token = login.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "a@example.com"


def test_login_rejects_bad_password(client):
    client.post(
        "/api/auth/register",
        json={"email": "b@example.com", "password": "correct-horse", "display_name": "Bea"},
    )
    response = client.post("/api/auth/login", json={"email": "b@example.com", "password": "wrong-password"})
    assert response.status_code == 401


def test_protected_route_requires_auth(client):
    response = client.get("/api/workspaces")
    assert response.status_code == 401
