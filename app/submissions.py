
import uuid

from .database import get_db


def submit_investigation(student_id, case_id):
    """
    Submit a completed investigation for instructor review.
    """

    if not student_id or not case_id:
        return None

    db = get_db()

    # Retrieve the student's saved investigation
    investigation = db.execute(
        """
        SELECT *
        FROM investigations
        WHERE student_id = ? AND case_id = ?
        """,
        (str(student_id), case_id)
    ).fetchone()

    if not investigation:
        return None
    # Prevent duplicate pending submissions
    existing_submission = db.execute(
        """
        SELECT id
        FROM submissions
        WHERE student_id = ?
        AND case_id = ?
        AND status = 'Pending'
        """,
        (str(student_id), case_id)
    ).fetchone()

    if existing_submission:
        return None
    
    # Only completed investigations can be submitted
    if investigation["status"] != "Completed":
        return None

    # Generate a unique submission reference
    submission_code = "FQ-" + uuid.uuid4().hex[:10].upper()

    cursor = db.execute(
        """
        INSERT INTO submissions (
            submission_code,
            student_id,
            case_id,
            investigator_name,
            findings,
            evidence_notes,
            answers
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            submission_code,
            str(student_id),
            case_id,
            investigation["investigator_name"],
            investigation["findings"],
            investigation["evidence_notes"],
            investigation["answers"]
        )
    )

    db.commit()

    return {
        "id": cursor.lastrowid,
        "submission_code": submission_code
    }


def get_student_submissions(student_id):
    """
    Retrieve submissions belonging to one student.
    """

    db = get_db()

    return db.execute(
        """
        SELECT *
        FROM submissions
        WHERE student_id = ?
        ORDER BY submitted_at DESC, id DESC
        """,
        (str(student_id),)
    ).fetchall()


def get_all_submissions():
    """
    Retrieve all submissions for instructor review.
    """

    db = get_db()

    return db.execute(
        """
        SELECT
            submissions.*,
            users.username AS student_username
        FROM submissions
        LEFT JOIN users
            ON submissions.student_id = CAST(users.id AS TEXT)
        ORDER BY
            CASE submissions.status
                WHEN 'Pending' THEN 0
                ELSE 1
            END,
            submissions.submitted_at DESC
        """
    ).fetchall()


def review_submission(
    submission_id,
    instructor_id,
    status,
    feedback=""
):
    """
    Approve or reject a student submission.
    """

    if status not in ("Approved", "Rejected"):
        return False

    if not submission_id or not instructor_id:
        return False

    db = get_db()

    cursor = db.execute(
        """
        UPDATE submissions
        SET
            status = ?,
            instructor_feedback = ?,
            reviewed_by = ?,
            reviewed_at = CURRENT_TIMESTAMP
        WHERE id = ?
        AND status = 'Pending'
        """,
        (
            status,
            feedback,
            int(instructor_id),
            int(submission_id)
        )
    )

    db.commit()

    return cursor.rowcount == 1
