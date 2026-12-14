# Online Quiz System (FastAPI)

## Run
    pip install -r requirements.txt
    # Linux/Mac
    export ADMIN_USERNAME=admin ADMIN_PASSWORD=choose-a-password SECRET_KEY=any-long-random-text-32-chars-min
    # Windows PowerShell
    $env:ADMIN_USERNAME="admin"; $env:ADMIN_PASSWORD="choose-a-password"; $env:SECRET_KEY="any-long-random-text-32-chars-min"
    uvicorn main:app --reload

API docs: http://127.0.0.1:8000/docs (use the Authorize button to log in)

Test: `pytest`

Database: SQLite by default. For MySQL, `pip install pymysql cryptography` and set
`DATABASE_URL=mysql+pymysql://user:password@localhost/quizdb`

## Endpoints
| Method | URL | Access |
|---|---|---|
| POST | /register, /login | Public |
| GET | /quizzes | Logged in |
| POST, PUT, DELETE | /quizzes, /quizzes/{id} | Admin |
| POST, GET | /quizzes/{id}/questions | Admin |
| PUT, DELETE | /questions/{id} | Admin |
| POST | /quizzes/{id}/start | Participant |
| POST | /attempts/{id}/submit | Participant |
| GET | /me/results | Participant |
| GET | /quizzes/{id}/leaderboard | Logged in |
| GET | /quizzes/{id}/stats | Admin |

## Bonus features
Timer (checked on the server), negative marking, random questions, certificate eligibility.
Quizzes with attempts are locked so old results stay correct.
