from app.extensions import db
from datetime import datetime

class SwaraAttempt(db.Model):
    """Model for an individual singing attempt on a specific swara within a practice run."""
    __tablename__ = 'swara_attempts'

    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey('practice_runs.id'), nullable=False)

    swara_index = db.Column(db.Integer, nullable=False)
    expected_swara = db.Column(db.String(20), nullable=False)
    detected_swara = db.Column(db.String(20), nullable=True)
    attempt_number = db.Column(db.Integer, default=1, nullable=False)

    mean_cents_deviation = db.Column(db.Float, nullable=True)
    cents_std_dev = db.Column(db.Float, nullable=True)
    duration_ms = db.Column(db.Float, default=0.0)

    accuracy_score = db.Column(db.Float, nullable=True)
    stability_score = db.Column(db.Float, nullable=True)
    composite_score = db.Column(db.Float, nullable=True)

    feedback_label = db.Column(db.String(50), nullable=True)  # e.g. 'in_tune', 'sharp', 'flat', 'unstable'

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f'<SwaraAttempt {self.id} (Run: {self.run_id}, Swara: {self.expected_swara}, Attempt: {self.attempt_number})>'
