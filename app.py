import os, sqlite3, secrets, random
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, abort

ROOT = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(ROOT, "hello.db")
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "hello-dev-key-change-before-deploy")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def deadline_expired(deadline):
    if not deadline:
        return False
    try:
        value = datetime.fromisoformat(deadline)
    except (TypeError, ValueError):
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value <= datetime.now(timezone.utc)

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS exams(
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          code TEXT NOT NULL UNIQUE, duration INTEGER NOT NULL DEFAULT 30,
          active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS questions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
          question TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL, c TEXT NOT NULL, d TEXT NOT NULL,
          correct TEXT NOT NULL CHECK(correct IN ('A','B','C','D')), position INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS attempts(
          id INTEGER PRIMARY KEY AUTOINCREMENT, exam_id INTEGER NOT NULL REFERENCES exams(id),
          student_name TEXT NOT NULL, roll_number TEXT NOT NULL, started_at TEXT NOT NULL,
          deadline_at TEXT,
          submitted_at TEXT, score INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
          fullscreen_exits INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'in_progress',
          UNIQUE(exam_id, roll_number));
        CREATE TABLE IF NOT EXISTS attempt_questions(
          attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
          question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
          position INTEGER NOT NULL,
          PRIMARY KEY(attempt_id, question_id),
          UNIQUE(attempt_id, position));
        CREATE TABLE IF NOT EXISTS answers(
          id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
          question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE, selected TEXT,
          updated_at TEXT NOT NULL, UNIQUE(attempt_id, question_id));
        CREATE TABLE IF NOT EXISTS activity(
          id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
          event TEXT NOT NULL, created_at TEXT NOT NULL);
        """)
        columns = {row["name"] for row in con.execute("PRAGMA table_info(attempts)")}
        if "deadline_at" not in columns:
            con.execute("ALTER TABLE attempts ADD COLUMN deadline_at TEXT")
            con.execute("""UPDATE attempts SET deadline_at = datetime(started_at, '+' ||
              (SELECT duration FROM exams WHERE exams.id=attempts.exam_id) || ' minutes')
              WHERE deadline_at IS NULL""")

init_db()

def ensure_attempt_question_order(con, attempt_id, exam_id):
    """Create one shuffled question sequence per attempt and keep it stable."""
    existing = con.execute(
        "SELECT COUNT(*) FROM attempt_questions WHERE attempt_id=?", (attempt_id,)
    ).fetchone()[0]
    if existing:
        return

    question_ids = [row[0] for row in con.execute(
        "SELECT id FROM questions WHERE exam_id=?", (exam_id,)
    ).fetchall()]
    random.SystemRandom().shuffle(question_ids)
    con.executemany(
        "INSERT INTO attempt_questions(attempt_id, question_id, position) VALUES(?,?,?)",
        [(attempt_id, question_id, position) for position, question_id in enumerate(question_ids, 1)],
    )

def finish_attempt(con, attempt_id):
    total = con.execute(
        "SELECT COUNT(*) FROM questions WHERE exam_id=(SELECT exam_id FROM attempts WHERE id=?)",
        (attempt_id,),
    ).fetchone()[0]
    score = con.execute("""SELECT COUNT(*) FROM answers a JOIN questions q ON q.id=a.question_id
      WHERE a.attempt_id=? AND a.selected=q.correct""", (attempt_id,)).fetchone()[0]
    con.execute("""UPDATE attempts SET status='submitted',submitted_at=?,score=?,total=?
      WHERE id=? AND status='in_progress'""", (now(), score, total, attempt_id))

def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapped

def current_attempt():
    aid = session.get("attempt_id")
    if not aid:
        return None
    with db() as con:
        return con.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()

def rank_for(aid):
    with db() as con:
        row = con.execute("SELECT exam_id,score,started_at,id FROM attempts WHERE id=?", (aid,)).fetchone()
        if not row:
            return None
        ahead = con.execute("""SELECT COUNT(*) FROM attempts WHERE exam_id=?
          AND (score>? OR (score=? AND
            (started_at<? OR (started_at=? AND id<?))))""",
          (row["exam_id"], row["score"], row["score"], row["started_at"],
           row["started_at"], row["id"])).fetchone()[0]
        total = con.execute("SELECT COUNT(*) FROM attempts WHERE exam_id=?", (row["exam_id"],)).fetchone()[0]
        return {"rank": ahead + 1, "total": total, "score": row["score"]}

@app.route("/")
def home():
    return render_template("home.html")

@app.route("/join", methods=["POST"])
def join():
    name = request.form.get("name", "").strip()
    roll = request.form.get("roll", "").strip()
    code = request.form.get("code", "").strip().upper()
    if not name or not roll or not code:
        flash("Please complete every field.")
        return redirect(url_for("home"))
    with db() as con:
        exam = con.execute("SELECT * FROM exams WHERE code=? AND active=1", (code,)).fetchone()
        if not exam:
            flash("The exam code is invalid or the exam is inactive.")
            return redirect(url_for("home"))
        total = con.execute("SELECT COUNT(*) FROM questions WHERE exam_id=?", (exam["id"],)).fetchone()[0]
        if total == 0:
            flash("This exam does not have any questions yet. Ask your teacher.")
            return redirect(url_for("home"))
        old = con.execute("SELECT * FROM attempts WHERE exam_id=? AND roll_number=?", (exam["id"], roll)).fetchone()
        if old:
            if old["status"] == "submitted":
                flash("This roll number has already submitted this test.")
                return redirect(url_for("home"))
            aid = old["id"]
        else:
            started_at = now()
            aid = con.execute("""INSERT INTO attempts(exam_id,student_name,roll_number,started_at,deadline_at,total)
              VALUES(?,?,?,?,?,?)""",
              (exam["id"], name, roll, started_at, None, total)).lastrowid
        # Existing attempts are also assigned a sequence once, without changing it on refresh.
        ensure_attempt_question_order(con, aid, exam["id"])
    session.clear()
    session["attempt_id"] = aid
    return redirect(url_for("test_page"))

@app.route("/test")
def test_page():
    attempt = current_attempt()
    if not attempt:
        return redirect(url_for("home"))
    if attempt["deadline_at"] and deadline_expired(attempt["deadline_at"]):
        with db() as con:
            finish_attempt(con, attempt["id"])
        return redirect(url_for("student_review"))
    if attempt["status"] == "submitted":
        return redirect(url_for("student_review"))
    with db() as con:
        exam = con.execute("SELECT * FROM exams WHERE id=?", (attempt["exam_id"],)).fetchone()
        ensure_attempt_question_order(con, attempt["id"], exam["id"])
        questions = con.execute("""SELECT q.* FROM attempt_questions aq
          JOIN questions q ON q.id=aq.question_id
          WHERE aq.attempt_id=? ORDER BY aq.position""", (attempt["id"],)).fetchall()
        saved = {r["question_id"]: r["selected"] for r in con.execute(
            "SELECT question_id,selected FROM answers WHERE attempt_id=?", (attempt["id"],))}
    if attempt["deadline_at"]:
        deadline = datetime.fromisoformat(attempt["deadline_at"])
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        remaining_seconds = max(0, int((deadline - datetime.now(timezone.utc)).total_seconds()))
    else:
        remaining_seconds = exam["duration"] * 60
    return render_template("test.html", attempt=attempt, exam=exam, questions=questions,
                           saved=saved, remaining_seconds=remaining_seconds,
                           start_required=attempt["deadline_at"] is None)

@app.route("/api/start", methods=["POST"])
def start_test():
    attempt = current_attempt()
    if not attempt or attempt["status"] != "in_progress":
        return jsonify(ok=False, error="Test is not active."), 403
    with db() as con:
        current = con.execute("""SELECT a.deadline_at,e.duration FROM attempts a
          JOIN exams e ON e.id=a.exam_id WHERE a.id=?""", (attempt["id"],)).fetchone()
        if not current:
            return jsonify(ok=False, error="Test not found."), 404
        if current["deadline_at"]:
            if deadline_expired(current["deadline_at"]):
                finish_attempt(con, attempt["id"])
                return jsonify(ok=False, error="The test time has expired."), 403
            deadline = datetime.fromisoformat(current["deadline_at"])
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            remaining_seconds = max(0, int((deadline - datetime.now(timezone.utc)).total_seconds()))
        else:
            started_at = now()
            deadline_at = (datetime.fromisoformat(started_at) +
                           timedelta(minutes=current["duration"])).isoformat(timespec="seconds")
            con.execute("UPDATE attempts SET started_at=?,deadline_at=? WHERE id=?",
                        (started_at, deadline_at, attempt["id"]))
            remaining_seconds = current["duration"] * 60
    return jsonify(ok=True, remaining_seconds=remaining_seconds)

@app.route("/api/answer", methods=["POST"])
def save_answer():
    attempt = current_attempt()
    if not attempt or attempt["status"] != "in_progress":
        return jsonify(ok=False, error="Test is not active."), 403
    if not attempt["deadline_at"]:
        return jsonify(ok=False, error="Start the test before saving answers."), 403
    if attempt["deadline_at"] and deadline_expired(attempt["deadline_at"]):
        with db() as con:
            finish_attempt(con, attempt["id"])
        return jsonify(ok=False, error="The test time has expired."), 403
    data = request.get_json(silent=True) or {}
    try:
        qid = int(data.get("question_id"))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Invalid question."), 400
    selected = data.get("selected")
    if selected not in ("A", "B", "C", "D", None, ""):
        return jsonify(ok=False, error="Invalid option."), 400
    with db() as con:
        q = con.execute("SELECT id FROM questions WHERE id=? AND exam_id=?", (qid, attempt["exam_id"])).fetchone()
        if not q:
            return jsonify(ok=False, error="Question not found."), 404
        con.execute("""INSERT INTO answers(attempt_id,question_id,selected,updated_at) VALUES(?,?,?,?)
          ON CONFLICT(attempt_id,question_id) DO UPDATE SET selected=excluded.selected,updated_at=excluded.updated_at""",
          (attempt["id"], qid, selected or None, now()))
        score = con.execute("""SELECT COUNT(*) FROM answers a JOIN questions q ON q.id=a.question_id
          WHERE a.attempt_id=? AND a.selected=q.correct""", (attempt["id"],)).fetchone()[0]
        con.execute("UPDATE attempts SET score=? WHERE id=?", (score, attempt["id"]))
    rank = rank_for(attempt["id"])
    return jsonify(ok=True, score=rank["score"], rank=rank["rank"], total=rank["total"])

@app.route("/api/rank")
def api_rank():
    attempt = current_attempt()
    if not attempt:
        return jsonify(ok=False), 403
    return jsonify(ok=True, **rank_for(attempt["id"]))

@app.route("/api/activity", methods=["POST"])
def log_activity():
    attempt = current_attempt()
    if not attempt or attempt["status"] != "in_progress":
        return jsonify(ok=False), 403
    event = str((request.get_json(silent=True) or {}).get("event", ""))[:80]
    allowed = {"fullscreen_entered", "fullscreen_exited", "tab_hidden", "tab_visible"}
    if event not in allowed:
        return jsonify(ok=False), 400
    with db() as con:
        con.execute("INSERT INTO activity(attempt_id,event,created_at) VALUES(?,?,?)", (attempt["id"], event, now()))
        if event == "fullscreen_exited":
            con.execute("UPDATE attempts SET fullscreen_exits=fullscreen_exits+1 WHERE id=?", (attempt["id"],))
    return jsonify(ok=True)

@app.route("/submit", methods=["POST"])
def submit_test():
    attempt = current_attempt()
    if not attempt:
        return redirect(url_for("home"))
    if not attempt["deadline_at"]:
        flash("Start the test in fullscreen before submitting.")
        return redirect(url_for("test_page"))
    if attempt["status"] != "submitted":
        with db() as con:
            finish_attempt(con, attempt["id"])
    return redirect(url_for("student_review"))

@app.route("/review")
def student_review():
    attempt = current_attempt()
    if not attempt:
        return redirect(url_for("home"))
    if attempt["status"] != "submitted":
        return redirect(url_for("test_page"))
    with db() as con:
        exam = con.execute("SELECT * FROM exams WHERE id=?", (attempt["exam_id"],)).fetchone()
        ensure_attempt_question_order(con, attempt["id"], attempt["exam_id"])
        rows = con.execute("""SELECT q.*,a.selected FROM attempt_questions aq
          JOIN questions q ON q.id=aq.question_id LEFT JOIN answers a
          ON a.question_id=q.id AND a.attempt_id=? WHERE aq.attempt_id=? ORDER BY aq.position""",
          (attempt["id"], attempt["id"])).fetchall()
    return render_template("review.html", attempt=attempt, rows=rows, exam=exam, rank=rank_for(attempt["id"]))

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        user = os.environ.get("ADMIN_USER", "raghu")
        password = os.environ.get("ADMIN_PASSWORD", "hari123om")
        if request.form.get("username") == user and secrets.compare_digest(request.form.get("password", ""), password):
            session.clear()
            session["admin"] = True
            session.permanent = request.form.get("remember") == "1"
            return redirect(url_for("admin_dashboard"))
        flash("Incorrect username or password.")
    return render_template("admin_login.html")

@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect(url_for("home"))

@app.route("/admin")
@admin_required
def admin_dashboard():
    with db() as con:
        exams = con.execute("""SELECT e.*,COUNT(a.id) joined,
          SUM(CASE WHEN a.status='submitted' THEN 1 ELSE 0 END) submitted
          FROM exams e LEFT JOIN attempts a ON a.exam_id=e.id GROUP BY e.id ORDER BY e.id DESC""").fetchall()
        question_rows = con.execute("SELECT * FROM questions ORDER BY exam_id,position,id").fetchall()
    questions_by_exam = {}
    for question in question_rows:
        questions_by_exam.setdefault(question["exam_id"], []).append(question)
    return render_template("admin.html", exams=exams, questions_by_exam=questions_by_exam)

@app.route("/admin/exam/create", methods=["POST"])
@admin_required
def create_exam():
    title = request.form.get("title", "").strip()
    code = request.form.get("code", "").strip().upper()
    try:
        duration = max(1, min(300, int(request.form.get("duration", "30"))))
    except ValueError:
        duration = 30
    if not title or not code:
        flash("Exam title and code are required.")
    else:
        try:
            with db() as con:
                con.execute("INSERT INTO exams(title,code,duration,active,created_at) VALUES(?,?,?,?,?)",
                            (title, code, duration, 1, now()))
            flash("Exam created. Add questions in its card.")
        except sqlite3.IntegrityError:
            flash("That exam code is already in use.")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/exam/<int:eid>/question", methods=["POST"])
@admin_required
def add_question(eid):
    q = request.form.get("question", "").strip()
    opts = [request.form.get(k, "").strip() for k in ("a", "b", "c", "d")]
    correct = request.form.get("correct", "")
    if not q or not all(opts) or correct not in ("A", "B", "C", "D"):
        flash("Fill in the question, all options, and correct answer.")
    else:
        with db() as con:
            if not con.execute("SELECT id FROM exams WHERE id=?", (eid,)).fetchone():
                abort(404)
            pos = con.execute("SELECT COALESCE(MAX(position),0)+1 FROM questions WHERE exam_id=?", (eid,)).fetchone()[0]
            con.execute("INSERT INTO questions(exam_id,question,a,b,c,d,correct,position) VALUES(?,?,?,?,?,?,?,?)",
                        (eid, q, *opts, correct, pos))
        flash("Question added.")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/exam/<int:eid>/toggle", methods=["POST"])
@admin_required
def toggle_exam(eid):
    with db() as con:
        con.execute("UPDATE exams SET active=1-active WHERE id=?", (eid,))
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/exam/<int:eid>/delete", methods=["POST"])
@admin_required
def delete_exam(eid):
    with db() as con:
        if not con.execute("SELECT id FROM exams WHERE id=?", (eid,)).fetchone():
            abort(404)
        con.execute("DELETE FROM attempts WHERE exam_id=?", (eid,))
        con.execute("DELETE FROM exams WHERE id=?", (eid,))
    flash("Test and its student results deleted.")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/exam/<int:eid>")
@admin_required
def exam_report(eid):
    with db() as con:
        exam = con.execute("SELECT * FROM exams WHERE id=?", (eid,)).fetchone()
        if not exam:
            abort(404)
        students = students_for_exam(con, eid)
        questions = con.execute("SELECT * FROM questions WHERE exam_id=? ORDER BY position,id", (eid,)).fetchall()
        wrong_answers = wrong_answers_for_exam(con, eid)
    return render_template("report.html", exam=exam, students=students, questions=questions,
                           wrong_answers=wrong_answers)

def students_for_exam(con, eid):
    return con.execute("""SELECT a.*,(SELECT COUNT(*) FROM answers x
      WHERE x.attempt_id=a.id AND x.selected IS NOT NULL) answered
      FROM attempts a WHERE a.exam_id=? ORDER BY a.score DESC,a.started_at ASC,a.id ASC""",
      (eid,)).fetchall()

def wrong_answers_for_exam(con, eid):
    rows = con.execute("""SELECT q.id question_id,a.student_name,a.roll_number,ans.selected,
      CASE ans.selected WHEN 'A' THEN q.a WHEN 'B' THEN q.b
        WHEN 'C' THEN q.c WHEN 'D' THEN q.d END selected_text
      FROM questions q JOIN answers ans ON ans.question_id=q.id
      JOIN attempts a ON a.id=ans.attempt_id AND a.exam_id=q.exam_id
      WHERE q.exam_id=? AND ans.selected IS NOT NULL AND ans.selected!=q.correct
      ORDER BY q.position,a.started_at,a.id""", (eid,)).fetchall()
    wrong_answers = {}
    for row in rows:
        wrong_answers.setdefault(row["question_id"], []).append({
            "student_name": row["student_name"],
            "roll_number": row["roll_number"],
            "selected": row["selected"],
            "selected_text": row["selected_text"],
        })
    return wrong_answers

@app.route("/admin/exam/<int:eid>/ranking")
@admin_required
def exam_ranking(eid):
    with db() as con:
        if not con.execute("SELECT id FROM exams WHERE id=?", (eid,)).fetchone():
            abort(404)
        students = students_for_exam(con, eid)
        wrong_answers = wrong_answers_for_exam(con, eid)
    return jsonify(
        students=[{
            "id": student["id"],
            "student_name": student["student_name"],
            "roll_number": student["roll_number"],
            "answered": student["answered"],
            "score": student["score"],
            "total": student["total"],
            "status": student["status"],
            "fullscreen_exits": student["fullscreen_exits"],
            "details_url": url_for("attempt_detail", aid=student["id"]),
        } for student in students],
        wrong_answers=wrong_answers,
    )

@app.route("/admin/attempt/<int:aid>")
@admin_required
def attempt_detail(aid):
    with db() as con:
        attempt = con.execute("SELECT a.*,e.title exam_title FROM attempts a JOIN exams e ON e.id=a.exam_id WHERE a.id=?", (aid,)).fetchone()
        if not attempt:
            abort(404)
        ensure_attempt_question_order(con, aid, attempt["exam_id"])
        rows = con.execute("""SELECT q.*,ans.selected FROM attempt_questions aq
          JOIN questions q ON q.id=aq.question_id LEFT JOIN answers ans
          ON ans.question_id=q.id AND ans.attempt_id=? WHERE aq.attempt_id=? ORDER BY aq.position""",
          (aid, aid)).fetchall()
        events = con.execute("SELECT * FROM activity WHERE attempt_id=? ORDER BY id DESC", (aid,)).fetchall()
    return render_template("attempt.html", attempt=attempt, rows=rows, events=events)

@app.route("/health")
def health():
    return {"status": "ok"}

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5006")), debug=False)
