import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["ADMIN_USERNAME"], os.environ["ADMIN_PASSWORD"] = "admin", "admin123"

from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def auth(name, password):
    r = client.post("/login", data={"username": name, "password": password})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_full_flow():
    admin = auth("admin", "admin123")
    assert client.post("/register", json={"username": "ravi", "password": "secret1"}).status_code == 201
    user = auth("ravi", "secret1")

    assert client.get("/quizzes").status_code == 401
    assert client.post("/quizzes", json={"title": "x"}, headers=user).status_code == 403
    quiz = client.post("/quizzes", json={"title": "Python", "negative_mark": 0.5}, headers=admin).json()["id"]
    for text in ["Q1", "Q2"]:
        body = {"text": text, "options": [{"text": "right", "is_correct": True}, {"text": "wrong"}]}
        assert client.post(f"/quizzes/{quiz}/questions", json=body, headers=admin).status_code == 201
    qid = client.get(f"/quizzes/{quiz}/questions", headers=admin).json()[0]["id"]
    assert client.put(f"/questions/{qid}", json=body, headers=admin).status_code == 200

    attempt = client.post(f"/quizzes/{quiz}/start", headers=user).json()
    assert "is_correct" not in str(attempt)
    q1, q2 = attempt["questions"]
    pick = lambda q, t: {"question_id": q["id"], "option_id": next(o["id"] for o in q["options"] if o["text"] == t)}
    url = f"/attempts/{attempt['attempt_id']}/submit"
    bad = {"answers": [{"question_id": q1["id"], "option_id": 9999}]}
    assert client.post(url, json=bad, headers=user).status_code == 400

    good = {"answers": [pick(q1, "right"), pick(q2, "wrong")]}
    result = client.post(url, json=good, headers=user).json()
    assert result["score"] == 0.5 and result["percentage"] == 25
    assert client.post(url, json=good, headers=user).status_code == 409
    assert client.delete(f"/quizzes/{quiz}", headers=admin).status_code == 409

    assert len(client.get("/me/results", headers=user).json()) == 1
    assert client.get(f"/quizzes/{quiz}/leaderboard", headers=user).json()[0]["username"] == "ravi"
    assert client.get(f"/quizzes/{quiz}/stats", headers=admin).json()["attempts"] == 1
