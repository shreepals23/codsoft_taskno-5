import hashlib, hmac, os, random, secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import JSON, ForeignKey, String, create_engine, select, update
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

# ---------- Config ----------
DB_URL = os.getenv("DATABASE_URL", "sqlite:///quiz.db")
SECRET = os.getenv("SECRET_KEY") or secrets.token_hex(32)
engine = create_engine(DB_URL, connect_args={"check_same_thread": False} if DB_URL.startswith("sqlite") else {})


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------- Models ----------
class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="participant")


class Quiz(Base):
    __tablename__ = "quizzes"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    time_limit_minutes: Mapped[int]
    negative_mark: Mapped[float]
    questions_per_attempt: Mapped[int]  # 0 = all questions
    pass_percentage: Mapped[float]
    questions: Mapped[list["Question"]] = relationship(cascade="all, delete-orphan")


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    quiz_id: Mapped[int] = mapped_column(ForeignKey("quizzes.id"))
    text: Mapped[str] = mapped_column(String(500))
    marks: Mapped[float]
    options: Mapped[list["Option"]] = relationship(cascade="all, delete-orphan")


class Option(Base):
    __tablename__ = "options"
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("questions.id"))
    text: Mapped[str] = mapped_column(String(300))
    is_correct: Mapped[bool]


class Result(Base):
    __tablename__ = "results"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    quiz_id: Mapped[int] = mapped_column(ForeignKey("quizzes.id"))
    question_ids: Mapped[list] = mapped_column(JSON)
    answers: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(default=now)
    submitted_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(20), default="in_progress")
    score: Mapped[float] = mapped_column(default=0)
    total: Mapped[float] = mapped_column(default=0)
    percentage: Mapped[float] = mapped_column(default=0)
    certificate_eligible: Mapped[bool] = mapped_column(default=False)


# ---------- Schemas ----------
class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=6, max_length=100)


class QuizIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    time_limit_minutes: int = Field(10, ge=1, le=300)
    negative_mark: float = Field(0, ge=0)
    questions_per_attempt: int = Field(0, ge=0)
    pass_percentage: float = Field(60, ge=0, le=100)


class OptionIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    is_correct: bool = False


class QuestionIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    marks: float = Field(1, gt=0)
    options: list[OptionIn] = Field(min_length=2, max_length=6)

    @field_validator("options")
    @classmethod
    def one_correct(cls, v):
        if sum(o.is_correct for o in v) != 1:
            raise ValueError("Exactly one option must be correct")
        return v


class Answer(BaseModel):
    question_id: int
    option_id: int


class Submission(BaseModel):
    answers: list[Answer]


# ---------- Auth ----------
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
    return f"{salt}${digest}"


def get_db():
    with Session(engine) as db:
        yield db


oauth2 = OAuth2PasswordBearer(tokenUrl="login")


def current_user(token: str = Depends(oauth2), db: Session = Depends(get_db)):
    try:
        user_id = int(jwt.decode(token, SECRET, algorithms=["HS256"])["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Invalid or expired token")
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(401, "User not found")
    return user


def admin_only(user: User = Depends(current_user)):
    if user.role != "admin":
        raise HTTPException(403, "Admin access required")
    return user


def participant_only(user: User = Depends(current_user)):
    if user.role != "participant":
        raise HTTPException(403, "Participant access required")
    return user


# ---------- App ----------
Base.metadata.create_all(engine)
if os.getenv("ADMIN_USERNAME") and os.getenv("ADMIN_PASSWORD"):
    with Session(engine) as db:
        if not db.scalar(select(User).where(User.username == os.getenv("ADMIN_USERNAME"))):
            db.add(User(username=os.getenv("ADMIN_USERNAME"),
                        password=hash_password(os.getenv("ADMIN_PASSWORD")), role="admin"))
            db.commit()

app = FastAPI(title="Online Quiz System")


def find(db, model, item_id):
    item = db.get(model, item_id)
    if not item:
        raise HTTPException(404, f"{model.__name__} not found")
    return item


def ensure_no_attempts(db, quiz_id):
    if db.scalar(select(Result.id).where(Result.quiz_id == quiz_id).limit(1)):
        raise HTTPException(409, "Quiz already has attempts, so it is locked")


def question_view(q, admin=False):
    options = [{"id": o.id, "text": o.text, **({"is_correct": o.is_correct} if admin else {})} for o in q.options]
    return {"id": q.id, "text": q.text, "marks": q.marks, "options": options}


def quiz_view(q):
    return {"id": q.id, "title": q.title, "time_limit_minutes": q.time_limit_minutes,
            "negative_mark": q.negative_mark, "questions_per_attempt": q.questions_per_attempt,
            "pass_percentage": q.pass_percentage, "question_count": len(q.questions)}


def result_view(r):
    return {"attempt_id": r.id, "quiz_id": r.quiz_id, "status": r.status, "score": r.score,
            "total": r.total, "percentage": r.percentage, "certificate_eligible": r.certificate_eligible,
            "started_at": r.started_at, "submitted_at": r.submitted_at}


def deadline(r, quiz):
    return r.started_at + timedelta(minutes=quiz.time_limit_minutes)


@app.post("/register", status_code=201)
def register(data: UserIn, db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.username == data.username)):
        raise HTTPException(409, "Username already taken")
    user = User(username=data.username, password=hash_password(data.password))
    db.add(user)
    db.commit()
    return {"id": user.id, "username": user.username, "role": user.role}


@app.post("/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == form.username))
    if not user or not hmac.compare_digest(user.password, hash_password(form.password, user.password.split("$")[0])):
        raise HTTPException(401, "Wrong username or password")
    token = jwt.encode({"sub": str(user.id), "exp": datetime.now(timezone.utc) + timedelta(hours=2)},
                       SECRET, algorithm="HS256")
    return {"access_token": token, "token_type": "bearer"}


# ---------- Quiz and question management ----------
@app.post("/quizzes", status_code=201)
def create_quiz(data: QuizIn, db: Session = Depends(get_db), _=Depends(admin_only)):
    quiz = Quiz(**data.model_dump())
    db.add(quiz)
    db.commit()
    return quiz_view(quiz)


@app.get("/quizzes")
def list_quizzes(db: Session = Depends(get_db), _=Depends(current_user)):
    return [quiz_view(q) for q in db.scalars(select(Quiz))]


@app.put("/quizzes/{quiz_id}")
def update_quiz(quiz_id: int, data: QuizIn, db: Session = Depends(get_db), _=Depends(admin_only)):
    quiz = find(db, Quiz, quiz_id)
    ensure_no_attempts(db, quiz_id)
    for key, value in data.model_dump().items():
        setattr(quiz, key, value)
    db.commit()
    return quiz_view(quiz)


@app.delete("/quizzes/{quiz_id}", status_code=204)
def delete_quiz(quiz_id: int, db: Session = Depends(get_db), _=Depends(admin_only)):
    quiz = find(db, Quiz, quiz_id)
    ensure_no_attempts(db, quiz_id)
    db.delete(quiz)
    db.commit()


@app.post("/quizzes/{quiz_id}/questions", status_code=201)
def add_question(quiz_id: int, data: QuestionIn, db: Session = Depends(get_db), _=Depends(admin_only)):
    find(db, Quiz, quiz_id)
    question = Question(quiz_id=quiz_id, text=data.text, marks=data.marks,
                        options=[Option(**o.model_dump()) for o in data.options])
    db.add(question)
    db.commit()
    return question_view(question, admin=True)


@app.get("/quizzes/{quiz_id}/questions")
def list_questions(quiz_id: int, db: Session = Depends(get_db), _=Depends(admin_only)):
    return [question_view(q, admin=True) for q in find(db, Quiz, quiz_id).questions]


@app.put("/questions/{question_id}")
def update_question(question_id: int, data: QuestionIn, db: Session = Depends(get_db), _=Depends(admin_only)):
    question = find(db, Question, question_id)
    ensure_no_attempts(db, question.quiz_id)
    question.text, question.marks = data.text, data.marks
    question.options = [Option(**o.model_dump()) for o in data.options]
    db.commit()
    return question_view(question, admin=True)


@app.delete("/questions/{question_id}", status_code=204)
def delete_question(question_id: int, db: Session = Depends(get_db), _=Depends(admin_only)):
    question = find(db, Question, question_id)
    ensure_no_attempts(db, question.quiz_id)
    db.delete(question)
    db.commit()


# ---------- Attempts ----------
@app.post("/quizzes/{quiz_id}/start")
def start_quiz(quiz_id: int, db: Session = Depends(get_db), user: User = Depends(participant_only)):
    quiz = find(db, Quiz, quiz_id)
    if not quiz.questions:
        raise HTTPException(400, "Quiz has no questions")
    attempt = db.scalar(select(Result).where(
        Result.user_id == user.id, Result.quiz_id == quiz_id, Result.status == "in_progress"))
    if attempt and now() > deadline(attempt, quiz):
        attempt.status = "expired"
        attempt = None
    if not attempt:
        count = min(quiz.questions_per_attempt or len(quiz.questions), len(quiz.questions))
        picked = random.sample(quiz.questions, count)  # random order and selection
        attempt = Result(user_id=user.id, quiz_id=quiz_id, question_ids=[q.id for q in picked],
                         total=sum(q.marks for q in picked))
        db.add(attempt)
    db.commit()
    return {"attempt_id": attempt.id, "expires_at_utc": deadline(attempt, quiz),
            "questions": [question_view(db.get(Question, i)) for i in attempt.question_ids]}


@app.post("/attempts/{attempt_id}/submit")
def submit(attempt_id: int, data: Submission, db: Session = Depends(get_db),
           user: User = Depends(participant_only)):
    attempt = find(db, Result, attempt_id)
    if attempt.user_id != user.id:
        raise HTTPException(404, "Result not found")
    if attempt.status != "in_progress":
        raise HTTPException(409, f"Attempt already {attempt.status}")
    quiz = db.get(Quiz, attempt.quiz_id)
    if now() > deadline(attempt, quiz):
        attempt.status = "expired"
        db.commit()
        raise HTTPException(400, "Time is over")

    chosen = {}
    for a in data.answers:
        if a.question_id not in attempt.question_ids:
            raise HTTPException(400, f"Question {a.question_id} is not part of this attempt")
        if a.question_id in chosen:
            raise HTTPException(400, f"Question {a.question_id} answered twice")
        option = db.get(Option, a.option_id)
        if not option or option.question_id != a.question_id:
            raise HTTPException(400, f"Invalid option for question {a.question_id}")
        chosen[a.question_id] = option

    score = sum(db.get(Question, qid).marks if o.is_correct else -quiz.negative_mark for qid, o in chosen.items())
    score = round(max(score, 0), 2)
    percentage = round(score / attempt.total * 100, 2)
    # Conditional update: two parallel submits cannot both succeed
    done = db.execute(update(Result).where(Result.id == attempt_id, Result.status == "in_progress").values(
        status="completed", submitted_at=now(), score=score, percentage=percentage,
        answers={str(q): o.id for q, o in chosen.items()},
        certificate_eligible=percentage >= quiz.pass_percentage))
    if done.rowcount != 1:
        raise HTTPException(409, "Attempt already submitted")
    db.commit()
    db.refresh(attempt)
    return result_view(attempt)


@app.get("/me/results")
def my_results(db: Session = Depends(get_db), user: User = Depends(participant_only)):
    rows = db.scalars(select(Result).where(Result.user_id == user.id).order_by(Result.id.desc()))
    return [result_view(r) for r in rows]


# ---------- Leaderboard and statistics ----------
def completed(db, quiz_id):
    return db.scalars(select(Result).where(Result.quiz_id == quiz_id, Result.status == "completed")).all()


@app.get("/quizzes/{quiz_id}/leaderboard")
def leaderboard(quiz_id: int, db: Session = Depends(get_db), _=Depends(current_user)):
    find(db, Quiz, quiz_id)
    best = {}
    # Higher percentage first, then less time taken; keeps each user's best attempt
    for r in sorted(completed(db, quiz_id), key=lambda r: (-r.percentage, r.submitted_at - r.started_at)):
        best.setdefault(r.user_id, r)
    return [{"rank": i, "username": db.get(User, r.user_id).username, "score": r.score,
             "percentage": r.percentage} for i, r in enumerate(list(best.values())[:10], 1)]


@app.get("/quizzes/{quiz_id}/stats")
def stats(quiz_id: int, db: Session = Depends(get_db), _=Depends(admin_only)):
    find(db, Quiz, quiz_id)
    scores = [r.percentage for r in completed(db, quiz_id)]
    passed = sum(r.certificate_eligible for r in completed(db, quiz_id))
    return {"attempts": len(scores), "average": round(sum(scores) / len(scores), 2) if scores else 0,
            "highest": max(scores, default=0), "lowest": min(scores, default=0),
            "pass_rate": round(passed / len(scores) * 100, 2) if scores else 0}
