from app import create_app
from app.extensions import db
import sqlalchemy

app = create_app()

with app.app_context():
    engine = db.engine
    inspector = sqlalchemy.inspect(engine)
    existing_tables = inspector.get_table_names()

    # Import model definitions before table creation
    from app.models.user import User
    from app.models.lesson import Lesson
    from app.models.practice_session import PracticeSession
    from app.models.practice_run import PracticeRun
    from app.models.swara_attempt import SwaraAttempt

    # Check if existing database unexpectedly contains older swara_attempts table with legacy session_id
    if 'swara_attempts' in existing_tables:
        swara_cols = [col['name'] for col in inspector.get_columns('swara_attempts')]
        if 'session_id' in swara_cols and 'run_id' not in swara_cols:
            print("ERROR: Existing 'swara_attempts' table has legacy schema ('session_id' instead of 'run_id')!")
            print("Please drop the legacy 'swara_attempts' table before re-running migrate_11.py.")
            raise RuntimeError("Database contains incompatible legacy 'swara_attempts' table with session_id.")

    # 1. Create 'practice_sessions' table if missing
    if 'practice_sessions' not in existing_tables:
        print("Creating 'practice_sessions' table...")
        PracticeSession.__table__.create(engine)
        print("Table 'practice_sessions' created successfully.")
    else:
        print("Table 'practice_sessions' already exists. Skipping.")

    # 2. Create 'practice_runs' table if missing
    if 'practice_runs' not in existing_tables:
        print("Creating 'practice_runs' table...")
        PracticeRun.__table__.create(engine)
        print("Table 'practice_runs' created successfully.")
    else:
        print("Table 'practice_runs' already exists. Skipping.")

    # 3. Create 'swara_attempts' table if missing
    if 'swara_attempts' not in existing_tables:
        print("Creating 'swara_attempts' table...")
        SwaraAttempt.__table__.create(engine)
        print("Table 'swara_attempts' created successfully.")
    else:
        print("Table 'swara_attempts' already exists. Skipping.")

    print("Migration 11 complete.")
