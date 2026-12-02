import csv

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import main


@pytest.fixture
def api(tmp_path, monkeypatch, fake_redis):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    main.Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "db", main.StudentDatabase(engine))
    monkeypatch.setattr(main, "auth_db", main.UserDatabase(engine))
    monkeypatch.setattr(main, "IMPORT_ROOT", tmp_path)
    memory = fake_redis
    with TestClient(main.app) as client:
        yield client, tmp_path, memory
    engine.dispose()


def authorize(client, username="testuser"):
    body = {"username": username, "password": "strongpassword123"}
    response = client.post("/auth/register", json=body)
    assert response.status_code == 201
    response = client.post("/auth/login", json=body)
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def new_student(grade=60):
    return {
        "last_name": "Иванов",
        "first_name": "Пётр",
        "faculty": "ФПМИ",
        "course": "Физика",
        "grade": grade,
    }


def write_csv(path):
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["Фамилия", "Имя", "Факультет", "Курс", "Оценка"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "Фамилия": "Ли",
                "Имя": "Иван",
                "Факультет": "АВТФ",
                "Курс": "Физика",
                "Оценка": 52,
            }
        )
        writer.writerow(
            {
                "Фамилия": "Ким",
                "Имя": "Петр",
                "Факультет": "ФПМИ",
                "Курс": "Информатика",
                "Оценка": 78,
            }
        )


def test_background_csv_import_and_status(api):
    client, folder, redis = api
    headers = authorize(client)
    write_csv(folder / "new.csv")
    result = client.post(
        "/students/import",
        json={"file_path": "new.csv"},
        headers=headers,
    )
    assert result.status_code == 202
    task_id = result.json()["task_id"]
    status = client.get(f"/tasks/{task_id}", headers=headers)
    assert status.status_code == 200
    assert status.json()["status"] == "done"
    assert status.json()["changed_count"] == 2
    assert len(client.get("/students", headers=headers).json()) == 2


def test_background_delete_and_invalidate_cache(api):
    client, folder, redis = api
    headers = authorize(client)
    a = client.post("/students", headers=headers, json=new_student(60))
    b = client.post("/students", headers=headers, json=new_student(70))
    first_id, second_id = a.json()["id"], b.json()["id"]
    first = client.get("/students", headers=headers)
    second = client.get("/students", headers=headers)
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"

    result = client.post(
        "/students/delete-batch",
        headers=headers,
        json={"ids": [first_id, first_id, 99999]},
    )
    assert result.status_code == 202
    job = client.get(f"/tasks/{result.json()['task_id']}", headers=headers)
    assert job.json()["status"] == "done"
    assert job.json()["changed_count"] == 1
    refreshed = client.get("/students", headers=headers)
    assert refreshed.headers["X-Cache"] == "MISS"
    assert [s["id"] for s in refreshed.json()] == [second_id]


def test_sync_crud_invalidates_cache(api):
    client, folder, redis = api
    headers = authorize(client)
    created = client.post("/students", headers=headers, json=new_student(60))
    student_id = created.json()["id"]
    assert (
        client.get(f"/students/{student_id}", headers=headers).headers["X-Cache"]
        == "MISS"
    )
    assert (
        client.get(f"/students/{student_id}", headers=headers).headers["X-Cache"]
        == "HIT"
    )
    updated = client.put(
        f"/students/{student_id}",
        headers=headers,
        json=new_student(90),
    )
    assert updated.status_code == 200
    after = client.get(f"/students/{student_id}", headers=headers)
    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["grade"] == 90


def test_background_routes_require_auth_and_write_access(api):
    client, folder, redis = api
    write_csv(folder / "new.csv")
    assert (
        client.post("/students/import", json={"file_path": "new.csv"}).status_code
        == 401
    )
    assert client.post("/students/delete-batch", json={"ids": [1]}).status_code == 401

    headers = authorize(client, "readonly")
    with main.auth_db.SessionLocal() as session:
        from sqlalchemy import select

        user = session.scalar(select(main.User).where(main.User.username == "readonly"))
        user.is_read_only = True
        session.commit()
    assert (
        client.post(
            "/students/import",
            json={"file_path": "new.csv"},
            headers=headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/students/delete-batch",
            json={"ids": [1]},
            headers=headers,
        ).status_code
        == 403
    )


def test_csv_path_restrictions(api):
    client, folder, redis = api
    headers = authorize(client)
    assert (
        client.post(
            "/students/import",
            headers=headers,
            json={"file_path": "../outside.csv"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/students/import",
            headers=headers,
            json={"file_path": "missing.csv"},
        ).status_code
        == 404
    )
    (folder / "notes.txt").write_text("hello", encoding="utf-8")
    assert (
        client.post(
            "/students/import",
            headers=headers,
            json={"file_path": "notes.txt"},
        ).status_code
        == 400
    )


def test_failed_csv_is_recorded(api):
    client, folder, redis = api
    headers = authorize(client)
    (folder / "bad.csv").write_text("wrong,headers\nA,B\n")
    scheduled = client.post(
        "/students/import",
        headers=headers,
        json={"file_path": "bad.csv"},
    )
    assert scheduled.status_code == 202
    job = client.get(f"/tasks/{scheduled.json()['task_id']}", headers=headers).json()
    assert job["status"] == "failed"
    assert job["changed_count"] == 0


def test_job_status_access_is_private(api):
    client, folder, redis = api
    first_headers = authorize(client, "firstuser")
    second_headers = authorize(client, "seconduser")
    result = client.post(
        "/students/delete-batch",
        headers=first_headers,
        json={"ids": [100]},
    )
    job_id = result.json()["task_id"]
    assert client.get(f"/tasks/{job_id}", headers=second_headers).status_code == 404
    assert client.get(f"/tasks/{job_id}").status_code == 401


def test_profile_is_cached_but_auth_is_checked(api):
    client, folder, redis = api
    headers = authorize(client)
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert any(k.startswith("profile:") for k in redis.values)
    assert client.post("/auth/logout", headers=headers).status_code == 200
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_invalid_batch_payload(api):
    client, folder, redis = api
    headers = authorize(client)
    assert (
        client.post(
            "/students/delete-batch", headers=headers, json={"ids": []}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/students/delete-batch", headers=headers, json={"ids": [-1]}
        ).status_code
        == 422
    )
