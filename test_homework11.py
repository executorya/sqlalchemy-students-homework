"""Функциональные тесты сервиса FastAPI."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import main


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    main.Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "db", main.StudentDatabase(engine))
    monkeypatch.setattr(main, "auth_db", main.UserDatabase(engine))

    with TestClient(main.app) as test_client:
        yield test_client

    engine.dispose()


@pytest.fixture
def credentials():
    return {
        "username": "teststudent",
        "password": "strongpassword123",
    }


@pytest.fixture
def student_data():
    return {
        "last_name": "Иванов",
        "first_name": "Пётр",
        "faculty": "ФПМИ",
        "course": "Физика",
        "grade": 85,
    }


def authorize(client, credentials):
    register = client.post("/auth/register", json=credentials)
    assert register.status_code == 201

    login = client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# 1. POST /auth/register — регистрация


def test_register_success(client, credentials):
    response = client.post("/auth/register", json=credentials)

    assert response.status_code == 201
    assert response.json()["username"] == "teststudent"
    assert response.json()["is_read_only"] is False
    assert "password" not in response.json()
    assert "password_hash" not in response.json()


def test_register_duplicate_username(client, credentials):
    assert client.post(
        "/auth/register", json=credentials
    ).status_code == 201

    response = client.post("/auth/register", json=credentials)

    assert response.status_code == 409


def test_register_invalid_data(client, credentials):
    invalid = {**credentials, "username": "ab", "password": "123"}
    response = client.post("/auth/register", json=invalid)

    assert response.status_code == 422


# 2. POST /auth/login — вход


def test_login_success(client, credentials):
    client.post("/auth/register", json=credentials)

    response = client.post("/auth/login", json=credentials)

    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"
    assert isinstance(response.json()["access_token"], str)
    assert response.json()["access_token"]


def test_login_wrong_password(client, credentials):
    client.post("/auth/register", json=credentials)
    invalid = {**credentials, "password": "incorrectpassword123"}

    response = client.post("/auth/login", json=invalid)

    assert response.status_code == 401


def test_login_unknown_user(client, credentials):
    response = client.post("/auth/login", json=credentials)

    assert response.status_code == 401


# 3. POST /auth/logout — выход


def test_logout_success_revokes_token(client, credentials):
    headers = authorize(client, credentials)

    response = client.post("/auth/logout", headers=headers)

    assert response.status_code == 200
    assert response.json()["message"] == "Выход выполнен"
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_logout_without_authorization(client):
    response = client.post("/auth/logout")

    assert response.status_code == 401


def test_logout_invalid_token(client):
    response = client.post(
        "/auth/logout", headers={"Authorization": "Bearer invalid"}
    )

    assert response.status_code == 401


# 4. GET /auth/me — текущий пользователь


def test_profile_authenticated(client, credentials):
    headers = authorize(client, credentials)

    response = client.get("/auth/me", headers=headers)

    assert response.status_code == 200
    assert response.json()["username"] == "teststudent"
    assert response.json()["is_read_only"] is False


def test_profile_without_authorization(client):
    response = client.get("/auth/me")

    assert response.status_code == 401


def test_profile_invalid_token(client):
    response = client.get(
        "/auth/me", headers={"Authorization": "Bearer invalid"}
    )

    assert response.status_code == 401


# 5. GET /students — защищённое чтение данных


def test_students_list_authenticated(client, credentials, student_data):
    headers = authorize(client, credentials)
    created = client.post(
        "/students", json=student_data, headers=headers
    )
    assert created.status_code == 201

    response = client.get("/students", headers=headers)

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["grade"] == 85


def test_students_list_without_authorization(client):
    response = client.get("/students")

    assert response.status_code == 401


def test_students_list_filter(client, credentials, student_data):
    headers = authorize(client, credentials)
    client.post("/students", json=student_data, headers=headers)
    other = {**student_data, "faculty": "АВТФ"}
    client.post("/students", json=other, headers=headers)

    response = client.get("/students?faculty=ФПМИ", headers=headers)

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["faculty"] == "ФПМИ"
