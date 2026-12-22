from app.extensions import db
from datetime import datetime

class PracticeSession(db.Model):
    """Model for a student's practice session of a lesson."""
    __tablename__ = 'practice_sessions'

    id = db.Column(db.Integer, primary_key=True)
    lesson_id = db.Column(db.Integer, db.ForeignKey('lessons.id'), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    session_mode = db.Column(db.String(50), default='self_paced')  # 'self_paced' or 'guided'

    total_expected_swaras = db.Column(db.Integer, default=0)
    completed_swaras_count = db.Column(db.Integer, default=0)
    overall_score = db.Column(db.Float, nullable=True)
    average_cents_deviation = db.Column(db.Float, nullable=True)
    average_stability_score = db.Column(db.Float, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    lesson = db.relationship('Lesson', backref=db.backref('practice_sessions', lazy=True, cascade='all, delete-orphan'))
    student = db.relationship('User', backref=db.backref('practice_sessions', lazy=True))
    runs = db.relationship('PracticeRun', backref=db.backref('session', lazy=True), lazy=True, cascade='all, delete-orphan')

    def __repr__(self):
        return f'<PracticeSession {self.id} (Lesson: {self.lesson_id}, Student: {self.student_id}, Mode: {self.session_mode})>'
