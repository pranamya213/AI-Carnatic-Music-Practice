from app.extensions import db
from datetime import datetime

class PracticeRun(db.Model):
    """Model for a single complete run of an expected swara sequence within a practice session."""
    __tablename__ = 'practice_runs'
    __table_args__ = (
        db.UniqueConstraint('session_id', 'run_number', name='uq_practice_run_session_run_number'),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('practice_sessions.id'), nullable=False)
    run_number = db.Column(db.Integer, nullable=False)

    total_expected_swaras = db.Column(db.Integer, default=0)
    completed_swaras_count = db.Column(db.Integer, default=0)
    overall_score = db.Column(db.Float, nullable=True)
    average_cents_deviation = db.Column(db.Float, nullable=True)
    average_stability_score = db.Column(db.Float, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    swara_attempts = db.relationship('SwaraAttempt', backref=db.backref('run', lazy=True), lazy=True, cascade='all, delete-orphan')

    def __repr__(self):
        return f'<PracticeRun {self.id} (Session: {self.session_id}, Run: {self.run_number})>'
