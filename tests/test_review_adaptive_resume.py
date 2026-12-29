"""Review DR SE_13 -> SE_18: phien luyen tap thich ung dang do phai lam tiep duoc tu Lich su."""
import pytest

from app.extensions import db
from app.models import Assessment, Attempt, AttemptAnswer
from tests.test_review_adaptive_expiry import _answer, _expire, _reload, _start, pool  # noqa: F401


def _history_item(client, attempt_id):
    res = client.get("/api/attempts")
    assert res.status_code == 200
    return next(item for item in res.get_json()["data"] if item["id"] == attempt_id)


def test_continue_link_opens_practice_page(login_as, pool):
    client = login_as("student")
    aid = _start(client, pool)["attempt_id"]
    url = _history_item(client, aid)["quiz_url"]
    page = client.get(url)
    assert page.status_code == 200
    assert f"resumeAttemptId: {aid}" in page.get_data(as_text=True)


def test_retake_link_of_finished_session_opens_setup(login_as, pool):
    client = login_as("student")
    data = _start(client, pool)
    aid = data["attempt_id"]
    _answer(client, aid, data["question"], True)
    assert client.post(f"/api/practice/{aid}/finish").status_code == 200
    page = client.get(_history_item(client, aid)["quiz_url"] + "&retake=1")
    assert page.status_code == 200
    assert "resumeAttemptId: null" in page.get_data(as_text=True)


def test_results_page_of_open_session_redirects_to_practice(login_as, pool):
    client = login_as("student")
    aid = _start(client, pool)["attempt_id"]
    assert client.get(f"/quiz/results?attempt_id={aid}", follow_redirects=True).status_code == 200


def test_resume_returns_pending_question_without_new_attempt(login_as, pool):
    client = login_as("student")
    data = _start(client, pool)
    aid = data["attempt_id"]
    q = _answer(client, aid, data["question"], True)
    pending = _answer(client, aid, q, False)
    attempts = db.session.query(Attempt).count()

    res = client.get(f"/api/practice/{aid}")
    assert res.status_code == 200, res.get_json()
    d = res.get_json()["data"]
    assert d["question"]["id"] == pending["id"]
    assert all("is_correct" not in o for o in d["question"]["options"])
    assert (d["question_number"], d["target_count"]) == (3, 5)
    assert (d["correct_answers"], d["answered_count"]) == (1, 2)
    assert db.session.query(Attempt).count() == attempts

    _answer(client, aid, d["question"], True)
    assert _reload(aid).correct_answers == 2


def test_resume_works_after_login_again(login_as, pool):
    client = login_as("student")
    data = _start(client, pool)
    aid = data["attempt_id"]
    pending = _answer(client, aid, data["question"], True)
    with client.session_transaction() as sess:
        sess.pop(f"adaptive_{aid}")
    d = client.get(f"/api/practice/{aid}").get_json()["data"]
    assert d["question"]["id"] == pending["id"]
    assert d["target_count"] == 10


def test_resume_expired_session_is_finalized_with_answers(login_as, pool):
    client = login_as("student")
    data = _start(client, pool)
    aid = data["attempt_id"]
    _answer(client, aid, data["question"], True)
    _expire(aid)
    res = client.get(f"/api/practice/{aid}")
    assert res.status_code == 409
    attempt = _reload(aid)
    assert (attempt.status, attempt.correct_answers, attempt.total_questions) == ("completed", 1, 1)


def test_resume_rejects_other_user_and_normal_quiz(login_as, pool, demo):
    client = login_as("student")
    aid = _start(client, pool)["attempt_id"]
    a = db.session.query(Assessment).filter(Assessment.is_active.is_(True)).first()
    client.get(f"/quiz?id={a.id}")
    normal = db.session.query(Attempt).filter_by(assessment_id=a.id).one().id
    assert client.get(f"/api/practice/{normal}").status_code == 400
    assert _history_item(client, normal)["quiz_url"] == f"/quiz?id={a.id}"
    client = login_as("admin")
    assert client.get(f"/api/practice/{aid}").status_code == 404
    assert db.session.query(AttemptAnswer).filter_by(attempt_id=aid).count() == 1
