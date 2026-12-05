
import os
import json
import uuid
from app.submissions import (
    submit_investigation,
    get_student_submissions
)
from app.submissions import (
    submit_investigation,
    get_student_submissions,
    get_all_submissions,
    review_submission
)
from app.activity import log_activity, get_recent_activities
from app.custody import (
    record_custody_event,
    get_custody_history,
    verify_custody_record
)
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    send_file,
    send_from_directory,
    current_app,
    abort
)

from app.verification import calculate_sha256, verify_sha256
from app.reports import create_investigation_pdf
from app.auth import hash_password, verify_password
from app.evidence import EVIDENCE
from app.cases import CASES
from app.guides import GUIDES
from app.database import init_db, get_db
from app.activity import log_activity

def create_app(test_config=None):
    app = Flask(__name__)

    app.config["SECRET_KEY"] = os.environ.get(
        "SECRET_KEY",
        "dev-only-change-this-key-before-deployment"
    )

    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = False
    app.config["PERMANENT_SESSION_LIFETIME"] = 1800

    # Apply test configuration before initializing database
    if test_config is not None:
        app.config.update(test_config)

    # Initialize SQLite database
    init_db(app)

    @app.route("/")
    def home():
        return render_template("index.html")

    # =================================
    # CASE LIBRARY
    # =================================

    @app.route("/cases")
    def case_library():
        return render_template("cases.html", cases=CASES)

    @app.route("/cases/<case_id>")
    def case_detail(case_id):

        selected_case = next(
            (case for case in CASES if case["id"] == case_id),
            None
        )

        if selected_case is None:
            abort(404)

        return render_template(
            "case_detail.html",
            case=selected_case
        )

    # =================================
    # LEARNING GUIDES
    # =================================

    @app.route("/guides")
    def guide_library():
        return render_template("guides.html", guides=GUIDES)

    @app.route("/guides/<case_id>")
    def guide_detail(case_id):

        selected_guide = next(
            (
                guide for guide in GUIDES
                if guide["case_id"] == case_id
            ),
            None
        )

        if selected_guide is None:
            abort(404)

        return render_template(
            "guide_detail.html",
            guide=selected_guide
        )

    # =================================
    # EVIDENCE LIBRARY
    # =================================

    @app.route("/evidence")
    def evidence_library():

        evidence_items = []

        for item in EVIDENCE:

            matching_case = next(
                (
                    case for case in CASES
                    if case["id"] == item["case_id"]
                ),
                None
            )

            if matching_case:
                evidence_items.append({
                    **item,
                    "case_title": matching_case["title"]
                })

        return render_template(
            "evidence_library.html",
            evidence_items=evidence_items
        )

    # =================================
    # DOWNLOAD EVIDENCE
    # =================================

    @app.route("/evidence/download/<evidence_id>")
    def download_evidence(evidence_id):

        evidence_item = next(
            (
                item for item in EVIDENCE
                if item["id"] == evidence_id
            ),
            None
        )

        if evidence_item is None:
            flash("Evidence dataset not found.")
            return redirect(url_for("evidence_library"))

        # Record download for logged-in students
        if "user_id" in session:

            log_activity(
                student_id=session["user_id"],
                action="Evidence Downloaded",
                details=f"Downloaded {evidence_item['title']}",
                case_id=evidence_item["case_id"]
            )
        # Record evidence handling in Chain of Custody
        if "user_id" in session:
            record_custody_event(
                student_id=session["user_id"],
                evidence_id=evidence_id,
                case_id=evidence_item["case_id"],
                action="Evidence Downloaded",
                details=f"Downloaded evidence file: {evidence_item['filename']}"
            )
        return send_from_directory(
            os.path.join(
                current_app.static_folder,
                "evidence"
            ),
            evidence_item["filename"],
            as_attachment=True
        )

    # =================================
    # INVESTIGATION WORKSPACE
    # =================================

    @app.route("/workspace/<case_id>", methods=["GET", "POST"])
    def investigation_workspace(case_id):

        selected_case = next(
            (case for case in CASES if case["id"] == case_id),
            None
        )

        selected_guide = next(
            (
                guide for guide in GUIDES
                if guide["case_id"] == case_id
            ),
            None
        )

        if selected_case is None or selected_guide is None:
            abort(404)

        # Require student login
        if "user_id" not in session:
            flash("Please log in to access the investigation workspace.")
            return redirect(url_for("login"))

        student_id = str(session["user_id"])
        db = get_db()

        if request.method == "POST":

            investigator_name = request.form.get(
                "investigator_name", ""
            )

            findings = request.form.get("findings", "")

            evidence_notes = request.form.get(
                "evidence_notes", ""
            )

            answers = {}

            for index, question in enumerate(
                selected_guide["questions"]
            ):
                answers[str(index)] = request.form.get(
                    f"answer_{index}", ""
                )

            db.execute("""
                INSERT INTO investigations (
                    student_id,
                    case_id,
                    investigator_name,
                    findings,
                    evidence_notes,
                    answers,
                    status,
                    updated_at
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?,
                    'In Progress',
                    CURRENT_TIMESTAMP
                )

                ON CONFLICT(student_id, case_id)
                DO UPDATE SET
                    investigator_name = excluded.investigator_name,
                    findings = excluded.findings,
                    evidence_notes = excluded.evidence_notes,
                    answers = excluded.answers,
                    status = 'In Progress',
                    updated_at = CURRENT_TIMESTAMP
            """, (
                student_id,
                case_id,
                investigator_name,
                findings,
                evidence_notes,
                json.dumps(answers)
            ))

            db.commit()

            # Record investigation save
            log_activity(
                student_id=student_id,
                action="Investigation Saved",
                details=f"Saved investigation for {selected_case['title']}",
                case_id=case_id
            )

            flash("Investigation progress saved successfully!")

            return redirect(
                url_for(
                    "investigation_workspace",
                    case_id=case_id
                )
            )

        # Record workspace opening
        log_activity(
            student_id=student_id,
            action="Investigation Opened",
            details=f"Opened investigation workspace for {selected_case['title']}",
            case_id=case_id
        )

        saved_record = db.execute("""
            SELECT *
            FROM investigations
            WHERE student_id = ? AND case_id = ?
        """, (student_id, case_id)).fetchone()

        saved_answers = {}

        if saved_record:
            saved_answers = json.loads(
                saved_record["answers"] or "{}"
            )

        return render_template(
            "workspace.html",
            case=selected_case,
            guide=selected_guide,
            record=saved_record,
            saved_answers=saved_answers
        )

    # =================================
    # COMPLETE INVESTIGATION
    # =================================

    @app.route("/workspace/<case_id>/complete", methods=["POST"])
    def complete_investigation(case_id):

        selected_case = next(
            (case for case in CASES if case["id"] == case_id),
            None
        )

        if selected_case is None:
            abort(404)

        if "user_id" not in session:
            flash("Please log in to update investigation status.")
            return redirect(url_for("login"))

        student_id = str(session["user_id"])
        db = get_db()

        result = db.execute("""
            UPDATE investigations
            SET status = 'Completed',
                updated_at = CURRENT_TIMESTAMP
            WHERE student_id = ? AND case_id = ?
        """, (student_id, case_id))

        db.commit()

        if result.rowcount == 0:

            flash(
                "Save your investigation before marking it completed."
            )

        else:

            # Record completion
            log_activity(
                student_id=student_id,
                action="Investigation Completed",
                details=f"Completed investigation for {selected_case['title']}",
                case_id=case_id
            )

            flash("Investigation marked as completed!")

        return redirect(
            url_for(
                "investigation_workspace",
                case_id=case_id
            )
        )

    # =================================
    # EVIDENCE VERIFICATION
    # =================================

    @app.route("/verification", methods=["GET", "POST"])
    def evidence_verification():

        calculated_hash = None
        reference_hash = ""
        verification_result = None
        filename = None
        error = None

        if request.method == "POST":

            uploaded_file = request.files.get("evidence_file")

            reference_hash = request.form.get(
                "reference_hash", ""
            ).strip()

            if not uploaded_file or not uploaded_file.filename:

                error = "Please select an evidence file."

            else:

                filename = uploaded_file.filename

                calculated_hash = calculate_sha256(
                    uploaded_file.stream
                )

                if reference_hash:
                    verification_result = verify_sha256(
                        calculated_hash,
                        reference_hash
                    )

        return render_template(
            "verification.html",
            calculated_hash=calculated_hash,
            reference_hash=reference_hash,
            verification_result=verification_result,
            filename=filename,
            error=error
        )

    # =================================
    # INVESTIGATION PDF REPORT
    # =================================

    @app.route("/report/<case_id>")
    def download_investigation_report(case_id):

        selected_case = next(
            (case for case in CASES if case["id"] == case_id),
            None
        )

        selected_guide = next(
            (
                guide for guide in GUIDES
                if guide["case_id"] == case_id
            ),
            None
        )

        if selected_case is None or selected_guide is None:
            abort(404)

        if "user_id" not in session:
            flash("Please log in to download your investigation report.")
            return redirect(url_for("login"))

        student_id = str(session["user_id"])
        db = get_db()

        saved_record = db.execute("""
            SELECT *
            FROM investigations
            WHERE student_id = ? AND case_id = ?
        """, (student_id, case_id)).fetchone()

        if saved_record is None:

            flash(
                "No saved investigation found. Please save your work first."
            )

            return redirect(
                url_for(
                    "investigation_workspace",
                    case_id=case_id
                )
            )

        pdf_buffer = create_investigation_pdf(
            selected_case,
            saved_record,
            selected_guide
        )

        # Record PDF download
        log_activity(
            student_id=student_id,
            action="Report Downloaded",
            details=f"Downloaded investigation report for {selected_case['title']}",
            case_id=case_id
        )

        filename = f"ForenQuest_Report_{case_id}.pdf"

        return send_file(
            pdf_buffer,
            as_attachment=True,
            download_name=filename,
            mimetype="application/pdf"
        )


    # =================================
    # STUDENT ACTIVITY HISTORY
    # =================================

    @app.route("/activity")
    def activity_history():

        if "user_id" not in session:
            flash("Please log in to view your activity history.")
            return redirect(url_for("login"))

        student_id = str(session["user_id"])

        activities = get_recent_activities(
            student_id,
            limit=50
        )

        # Attach readable case titles
        case_titles = {
            case["id"]: case["title"]
            for case in CASES
        }

        return render_template(
            "activity.html",
            activities=activities,
            case_titles=case_titles
        )

   
    # =================================
    # EVIDENCE CHAIN OF CUSTODY
    # =================================

    @app.route("/custody")
    def custody_history():

        if "user_id" not in session:
            flash("Please log in to view custody history.")
            return redirect(url_for("login"))

        student_id = str(session["user_id"])

        custody_records = get_custody_history(
            student_id,
            limit=100
        )

        evidence_titles = {
            item["id"]: item["title"]
            for item in EVIDENCE
        }

        case_titles = {
            case["id"]: case["title"]
            for case in CASES
        }

        # Verify each record's SHA-256 integrity hash
        custody_status = {}

        for record in custody_records:

            if record["record_hash"]:
                custody_status[record["id"]] = (
                    verify_custody_record(record)
                )
            else:
                custody_status[record["id"]] = None

        return render_template(
            "custody.html",
            custody_records=custody_records,
            evidence_titles=evidence_titles,
            case_titles=case_titles,
            custody_status=custody_status
        )


    # =================================
    # STUDENT SUBMISSIONS
    # =================================

    @app.route("/submissions")
    def student_submissions():

        if "user_id" not in session:
            flash("Please log in to view your submissions.")
            return redirect(url_for("login"))

        student_id = str(session["user_id"])
        db = get_db()

        completed_investigations = db.execute(
            """
            SELECT *
            FROM investigations
            WHERE student_id = ?
            AND status = 'Completed'
            ORDER BY updated_at DESC
            """,
            (student_id,)
        ).fetchall()

        submissions = get_student_submissions(student_id)

        case_titles = {
            case["id"]: case["title"]
            for case in CASES
        }

        pending_cases = {
            submission["case_id"]
            for submission in submissions
            if submission["status"] == "Pending"
        }

        return render_template(
            "submissions.html",
            completed_investigations=completed_investigations,
            submissions=submissions,
            case_titles=case_titles,
            pending_cases=pending_cases
        )


    @app.route("/submit/<case_id>", methods=["POST"])
    def submit_case(case_id):

        if "user_id" not in session:
            flash("Please log in before submitting an investigation.")
            return redirect(url_for("login"))

        # Validate the requested case
        valid_case_ids = [case["id"] for case in CASES]

        if case_id not in valid_case_ids:
            flash("Invalid forensic case.")
            return redirect(url_for("student_submissions"))

        student_id = str(session["user_id"])

        result = submit_investigation(
            student_id,
            case_id
        )

        if result:
            flash(
                f"Investigation submitted successfully. "
                f"Reference: {result['submission_code']}"
            )
        else:
            flash(
                "Submission failed. Make sure the investigation "
                "is completed and has not already been submitted."
            )

        return redirect(url_for("student_submissions"))

    # =================================
    # INSTRUCTOR REVIEW DASHBOARD
    # =================================

    @app.route("/instructor/submissions")
    def instructor_submissions():

        if "user_id" not in session:
            flash("Please log in first.")
            return redirect(url_for("login"))

        db = get_db()

        instructor = db.execute(
            "SELECT role FROM users WHERE id = ?",
            (session["user_id"],)
        ).fetchone()

        if not instructor or instructor["role"] != "instructor":
            flash("Access denied. Instructor privileges required.")
            return redirect(url_for("student_dashboard"))

        submissions = get_all_submissions()

        case_titles = {
            case["id"]: case["title"]
            for case in CASES
        }

        return render_template(
            "instructor_submissions.html",
            submissions=submissions,
            case_titles=case_titles
        )


    @app.route(
        "/instructor/review/<int:submission_id>",
        methods=["POST"]
    )
    def instructor_review(submission_id):

        if "user_id" not in session:
            flash("Please log in first.")
            return redirect(url_for("login"))

        db = get_db()

        instructor = db.execute(
            "SELECT role FROM users WHERE id = ?",
            (session["user_id"],)
        ).fetchone()

        if not instructor or instructor["role"] != "instructor":
            flash("Access denied. Instructor privileges required.")
            return redirect(url_for("student_dashboard"))

        status = request.form.get("status", "").strip()
        feedback = request.form.get("feedback", "").strip()

        if status not in ("Approved", "Rejected"):
            flash("Invalid review decision.")
            return redirect(url_for("instructor_submissions"))

        if not feedback:
            flash("Please provide instructor feedback.")
            return redirect(url_for("instructor_submissions"))

        success = review_submission(
            submission_id=submission_id,
            instructor_id=session["user_id"],
            status=status,
            feedback=feedback
        )

        if success:
            flash("Submission reviewed successfully.")
        else:
            flash("Submission not found or already reviewed.")

        return redirect(url_for("instructor_submissions"))

    # =================================
    # STUDENT DASHBOARD
    # =================================

    @app.route("/dashboard")
    def student_dashboard():

        if "user_id" not in session:
            flash("Please log in to access your dashboard.")
            return redirect(url_for("login"))

        student_id = str(session["user_id"])
        db = get_db()

        saved_records = db.execute("""
            SELECT case_id, status, updated_at
            FROM investigations
            WHERE student_id = ?
            ORDER BY updated_at DESC
        """, (student_id,)).fetchall()

        saved_case_ids = [
            record["case_id"] for record in saved_records
        ]

        case_statuses = {
            record["case_id"]: record["status"]
            for record in saved_records
        }

        total_cases = len(CASES)
        saved_count = len(saved_records)

        completed_count = sum(
            1 for record in saved_records
            if record["status"] == "Completed"
        )

        in_progress_count = sum(
            1 for record in saved_records
            if record["status"] == "In Progress"
        )

        not_started_count = total_cases - saved_count

        return render_template(
            "dashboard.html",
            cases=CASES,
            total_cases=total_cases,
            saved_count=saved_count,
            saved_case_ids=saved_case_ids,
            saved_records=saved_records,
            case_statuses=case_statuses,
            completed_count=completed_count,
            in_progress_count=in_progress_count,
            not_started_count=not_started_count
        )

    # =================================
    # STUDENT REGISTRATION
    # =================================

    @app.route("/register", methods=["GET", "POST"])
    def register():

        if request.method == "POST":

            username = request.form.get(
                "username", ""
            ).strip()

            email = request.form.get(
                "email", ""
            ).strip().lower()

            password = request.form.get("password", "")

            if not username or not email or not password:
                flash("All fields are required.")
                return redirect(url_for("register"))

            if len(username) < 3 or len(username) > 30:
                flash("Username must be between 3 and 30 characters.")
                return redirect(url_for("register"))

            if not username.replace("_", "").isalnum():
                flash(
                    "Username can contain only letters, numbers and underscores."
                )
                return redirect(url_for("register"))

            if len(email) > 254 or "@" not in email:
                flash("Please enter a valid email address.")
                return redirect(url_for("register"))

            if len(password) < 8:
                flash("Password must contain at least 8 characters.")
                return redirect(url_for("register"))

            if len(password) > 128:
                flash("Password cannot exceed 128 characters.")
                return redirect(url_for("register"))

            db = get_db()

            existing_user = db.execute("""
                SELECT id FROM users
                WHERE username = ? OR email = ?
            """, (username, email)).fetchone()

            if existing_user:
                flash("Username or email already exists.")
                return redirect(url_for("register"))

            password_hash = hash_password(password)

            cursor = db.execute("""
                INSERT INTO users (
                    username,
                    email,
                    password_hash
                )
                VALUES (?, ?, ?)
            """, (username, email, password_hash))

            db.commit()

            # Record account registration
            log_activity(
                student_id=cursor.lastrowid,
                action="Account Created",
                details=f"Created ForenQuest account: {username}"
            )

            flash("Registration successful! Please log in.")
            return redirect(url_for("login"))

        return render_template("register.html")

    # =================================
    # STUDENT LOGIN
    # =================================

    @app.route("/login", methods=["GET", "POST"])
    def login():

        if request.method == "POST":

            username = request.form.get(
                "username", ""
            ).strip()

            password = request.form.get("password", "")

            db = get_db()

            user = db.execute("""
                SELECT * FROM users
                WHERE username = ?
            """, (username,)).fetchone()

            if user is None or not verify_password(
                user["password_hash"], password
            ):

                flash("Invalid username or password.")
                return redirect(url_for("login"))

            session.clear()

            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session.permanent = True

            # Record successful login
            log_activity(
                student_id=user["id"],
                action="Student Logged In",
                details=f"{user['username']} logged into ForenQuest"
            )

            flash("Login successful!")

            return redirect(url_for("student_dashboard"))

        return render_template("login.html")

    # =================================
    # STUDENT LOGOUT
    # =================================

    @app.route("/logout")
    def logout():

        student_id = session.get("user_id")
        username = session.get("username")

        # Record logout before clearing the session
        if student_id is not None:

            log_activity(
                student_id=student_id,
                action="Student Logged Out",
                details=f"{username} logged out of ForenQuest"
            )

        session.clear()

        flash("You have been logged out.")

        return redirect(url_for("login"))

    return app
