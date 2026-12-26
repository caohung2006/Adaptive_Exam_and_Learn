"""Review DR SE_13 -> SE_18: phien luyen tap thich ung het han phai giu cau da tra loi."""
from datetime import timedelta

import pytest

from app.extensions import db
from app.models import Assessment, Attempt, AttemptAnswer, Question, QuestionOption, Subject
from app.models.schema import utcnow


@pytest.fixture
def pool(app, demo):
    subject = Subject(code="RV-ADAPT", name="Review adaptive")
    db.session.add(subject)
    db.session.flush()
    for n in range(4):
        q = Question(subject_id=subject.id, topic="RV", content=f"Q{n}", difficulty=5)
        q.options = [QuestionOption(content=f"O{i}", is_correct=(i == 0)) for i in range(4)]
        db.session.add(q)
    db.session.commit()
    return subject.id


def _start(client, subject_id):
    res = client.post("/api/practice/start", json={"subject_id": subject_id, "target_count": 5})
    assert res.status_code == 201, res.get_json()
    return res.get_json()["data"]


def _answer(client, attempt_id, question, correct):
    opts = db.session.query(QuestionOption).filter_by(question_id=question["id"]).all()
    opt = next(o for o in opts if o.is_correct is correct)
    res = client.post(
        f"/api/practice/{attempt_id}/answer",
        json={"question_id": question["id"], "selected_option_id": opt.id},
    )
    assert res.status_code == 200, res.get_json()
    return res.get_json()["data"]["next_question"]


def _expire(attempt_id, minutes=61):
    attempt = db.session.get(Attempt, attempt_id)
    attempt.start_time = utcnow() - timedelta(minutes=minutes)
    db.session.commit()


def _reload(attempt_id):
    db.session.expire_all()
    return db.session.get(Attempt, attempt_id)


@pytest.mark.parametrize("role,trigger", [
    ("student", "/api/attempts/summary"),
    ("student", "/api/attempts"),
    ("student", "/quiz/results?attempt_id={id}"),
    ("admin", "/api/admin/overview"),
])
def test_expired_adaptive_attempt_keeps_answered_questions(login_as, pool, role, trigger):
    client = login_as("student")
    data = _start(client, pool)
    aid = data["attempt_id"]
    q = _answer(client, aid, data["question"], True)
    q = _answer(client, aid, q, True)
    _answer(client, aid, q, False)          # 2 dung / 3 da tra loi, cau 4 dang cho
    _expire(aid)

    login_as(role)
    assert client.get(trigger.format(id=aid)).status_code == 200

    attempt = _reload(aid)
    assert attempt.status == "completed"
    assert (attempt.correct_answers, attempt.total_questions) == (2, 3)
    assert attempt.score == pytest.approx(66.7)
    assert db.session.query(AttemptAnswer).filter_by(attempt_id=aid).count() == 3


def test_expired_adaptive_attempt_without_answer_is_abandoned(login_as, pool):
    client = login_as("student")
    aid = _start(client, pool)["attempt_id"]
    _expire(aid)
    assert client.get("/api/attempts/summary").status_code == 200
    attempt = _reload(aid)
    assert attempt.status == "abandoned"
    assert attempt.score is None


def test_adaptive_attempt_before_deadline_is_untouched(login_as, pool):
    client = login_as("student")
    data = _start(client, pool)
    aid = data["attempt_id"]
    _answer(client, aid, data["question"], True)
    _expire(aid, minutes=59)
    assert client.get("/api/attempts/summary").status_code == 200
    attempt = _reload(aid)
    assert attempt.status == "in_progress"
    assert attempt.correct_answers == 1


def test_expired_normal_quiz_still_graded_from_assessment(login_as, demo):
    client = login_as("student")
    a = db.session.query(Assessment).filter(Assessment.is_active.is_(True)).first()
    assert client.get(f"/quiz?id={a.id}").status_code == 200
    att = db.session.query(Attempt).filter_by(assessment_id=a.id).one()
    aid, total = att.id, len(a.assessment_questions)
    q = a.assessment_questions[0].question
    opt = next(o for o in q.options if o.is_correct)
    assert client.post(f"/api/attempts/{aid}/answers",
                       json={"question_id": q.id, "selected_option_id": opt.id}).status_code == 200
    _expire(aid, minutes=a.duration_minutes + 1)
    client.get("/api/attempts/summary")
    att = _reload(aid)
    assert (att.status, att.correct_answers, att.total_questions) == ("completed", 1, total)
