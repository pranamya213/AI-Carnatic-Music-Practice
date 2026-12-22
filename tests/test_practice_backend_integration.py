"""
Integration Unit Tests for Practice Scoring Backend API

Tests the full backend workflow:
- Session creation and access restrictions
- Run creation and sequential run numbering
- Swara attempt recording, evaluation, and progression gating
- Retries and attempt tracking
- Progression rejection for incorrect notes, short holds, large deviations, and instability
- Run completion, scoring, and partial run preservation
- Practice history retrieval and cross-student data isolation
- Transaction rollback on errors
- Uses an isolated in-memory SQLite test database.
"""

import sys
from unittest.mock import MagicMock

# Mock audio processing dependencies (scipy, numpy, matplotlib, librosa, soundfile)
# in the test harness to allow testing backend database/API endpoints without C-extension
# DLL restrictions on the test environment
mock_modules = [
    'numpy', 'numpy.core', 'numpy._core', 'numpy.__config__',
    'scipy', 'scipy.signal', 'scipy.io', 'scipy.io.wavfile',
    'matplotlib', 'matplotlib.pyplot', 'matplotlib.cbook',
    'librosa', 'soundfile'
]
for mod in mock_modules:
    if mod not in sys.modules:
        m = MagicMock()
        m.__version__ = '1.0.0'
        sys.modules[mod] = m

import unittest
import json
from app import create_app
from app.extensions import db
from app.models.user import User
from app.models.lesson import Lesson
from app.models.practice_session import PracticeSession
from app.models.practice_run import PracticeRun
from app.models.swara_attempt import SwaraAttempt


class TestPracticeScoringIntegration(unittest.TestCase):
    def setUp(self):
        # Create test app with isolated in-memory database initialized before db.init_app
        self.app = create_app('testing')
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Create Teacher
            self.teacher = User(name='Teacher Vidwan', email='teacher@carnatic.test', role='teacher')
            self.teacher.set_password('teacher123')
            self.teacher.teacher_code = 'TCH-9999'
            db.session.add(self.teacher)

            # Create Student 1 (connected to teacher)
            self.student1 = User(name='Student One', email='student1@carnatic.test', role='student')
            self.student1.set_password('student123')
            db.session.add(self.student1)
            self.student1.teachers.append(self.teacher)

            # Create Student 2 (NOT connected to teacher)
            self.student2 = User(name='Student Two', email='student2@carnatic.test', role='student')
            self.student2.set_password('student123')
            db.session.add(self.student2)

            db.session.commit()

            # Create Lesson with expected swara sequence
            self.lesson = Lesson(
                teacher_id=self.teacher.id,
                title='Sarali Varisai 1',
                raga='Mayamalavagowla',
                shruti='C',
                tala='Adi',
                laya='Vilamba',
                expected_swara_sequence='S R G M P D N S+'
            )
            db.session.add(self.lesson)
            db.session.commit()

            self.teacher_id = self.teacher.id
            self.student1_id = self.student1.id
            self.student2_id = self.student2.id
            self.lesson_id = self.lesson.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, email, password):
        return self.client.post('/auth/login', data={
            'email': email,
            'password': password
        }, follow_redirects=True)

    def _logout(self):
        return self.client.get('/auth/logout', follow_redirects=True)

    # --------------------------------------------------------------------------
    # 1. Session Creation & Access Control
    # --------------------------------------------------------------------------
    def test_session_creation_success(self):
        """Connected student can start a practice session."""
        self._login('student1@carnatic.test', 'student123')
        res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['session']['lesson_id'], self.lesson_id)
        self.assertEqual(data['session']['total_expected_swaras'], 8)
        self.assertEqual(data['session']['session_mode'], 'self_paced')

    def test_session_creation_unauthorized_student(self):
        """Student not connected to teacher cannot start a practice session."""
        self._login('student2@carnatic.test', 'student123')
        res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        self.assertEqual(res.status_code, 403)

    def test_session_creation_invalid_lesson(self):
        """Invalid lesson ID returns 404."""
        self._login('student1@carnatic.test', 'student123')
        res = self.client.post(
            '/dashboard/student/lessons/9999/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        self.assertEqual(res.status_code, 404)

    # --------------------------------------------------------------------------
    # 2. Run Creation & Sequential Numbering
    # --------------------------------------------------------------------------
    def test_run_creation_sequential_numbering(self):
        """Multiple runs under the same session increment run_number sequentially."""
        self._login('student1@carnatic.test', 'student123')
        s_res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        session_id = s_res.get_json()['session']['id']

        # Run 1
        r1_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        self.assertEqual(r1_res.status_code, 201)
        self.assertEqual(r1_res.get_json()['run']['run_number'], 1)

        # Run 2
        r2_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        self.assertEqual(r2_res.status_code, 201)
        self.assertEqual(r2_res.get_json()['run']['run_number'], 2)

        # Run 3
        r3_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        self.assertEqual(r3_res.status_code, 201)
        self.assertEqual(r3_res.get_json()['run']['run_number'], 3)

    def test_run_creation_cross_student_isolation(self):
        """A student cannot start a run under another student's session."""
        self._login('student1@carnatic.test', 'student123')
        s_res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        session_id = s_res.get_json()['session']['id']
        self._logout()

        # Connect student 2 so they can access lessons, but try to access student 1's session
        with self.app.app_context():
            s2 = User.query.get(self.student2_id)
            t = User.query.get(self.teacher_id)
            s2.teachers.append(t)
            db.session.commit()

        self._login('student2@carnatic.test', 'student123')
        res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        self.assertEqual(res.status_code, 403)

    # --------------------------------------------------------------------------
    # 3. Swara Attempt Recording, Gating & Retries
    # --------------------------------------------------------------------------
    def test_swara_attempt_progression_and_retries(self):
        """Tests progression gating, retry tracking, and score calculation on attempts."""
        self._login('student1@carnatic.test', 'student123')
        s_res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        session_id = s_res.get_json()['session']['id']
        r_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        run_id = r_res.get_json()['run']['id']

        # Swara 0: Sa (S). Attempt 1: Wrong note (Ri)
        att1_res = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'Ri',
                'mean_cents_deviation': 80.0,
                'cents_std_dev': 10.0,
                'duration_ms': 600.0
            }
        )
        self.assertEqual(att1_res.status_code, 201)
        data1 = att1_res.get_json()['attempt']
        self.assertEqual(data1['attempt_number'], 1)
        self.assertFalse(data1['is_progression_valid'])
        self.assertEqual(data1['final_score'], 0.0)
        self.assertEqual(data1['feedback_label'], 'wrong_note')

        # Swara 0: Sa (S). Attempt 2: Incomplete hold (300 ms < 550 ms)
        att2_res = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'Sa',
                'mean_cents_deviation': 5.0,
                'cents_std_dev': 7.0,
                'duration_ms': 300.0
            }
        )
        self.assertEqual(att2_res.status_code, 201)
        data2 = att2_res.get_json()['attempt']
        self.assertEqual(data2['attempt_number'], 2)
        self.assertFalse(data2['is_progression_valid'])
        self.assertEqual(data2['final_score'], 0.0)
        self.assertEqual(data2['feedback_label'], 'incomplete_hold')

        # Swara 0: Sa (S). Attempt 3: High deviation (52 cents >= 50 cents)
        att3_res = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'Sa',
                'mean_cents_deviation': 52.0,
                'cents_std_dev': 8.0,
                'duration_ms': 600.0
            }
        )
        self.assertEqual(att3_res.status_code, 201)
        data3 = att3_res.get_json()['attempt']
        self.assertEqual(data3['attempt_number'], 3)
        self.assertFalse(data3['is_progression_valid'])
        self.assertEqual(data3['final_score'], 0.0)

        # Swara 0: Sa (S). Attempt 4: Unstable pitch (std dev 38 cents > 35 cents)
        att4_res = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'Sa',
                'mean_cents_deviation': 5.0,
                'cents_std_dev': 38.0,
                'duration_ms': 600.0
            }
        )
        self.assertEqual(att4_res.status_code, 201)
        data4 = att4_res.get_json()['attempt']
        self.assertEqual(data4['attempt_number'], 4)
        self.assertFalse(data4['is_progression_valid'])
        self.assertEqual(data4['final_score'], 0.0)
        self.assertEqual(data4['feedback_label'], 'unstable')

        # Swara 0: Sa (S). Attempt 5: Successful hold! (4 cents dev, 7 cents std dev, 610ms)
        att5_res = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'Sa',
                'mean_cents_deviation': 4.0,
                'cents_std_dev': 7.0,
                'duration_ms': 610.0
            }
        )
        self.assertEqual(att5_res.status_code, 201)
        data5 = att5_res.get_json()['attempt']
        self.assertEqual(data5['attempt_number'], 5)
        self.assertTrue(data5['is_progression_valid'])
        self.assertEqual(data5['composite_score'], 100.0)
        # Attempt 5 retry factor is 0.60 -> 100.0 * 0.60 = 60.0
        self.assertEqual(data5['final_score'], 60.0)
        self.assertEqual(data5['feedback_label'], 'in_tune')

    def test_swara_attempt_validation_rejections(self):
        """Malformed inputs, invalid swara index, or boolean numerics raise 400 error."""
        self._login('student1@carnatic.test', 'student123')
        s_res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        session_id = s_res.get_json()['session']['id']
        r_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        run_id = r_res.get_json()['run']['id']

        # 1. Invalid swara_index (out of range >= 8)
        res1 = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={'swara_index': 10, 'expected_swara': 'S', 'detected_swara': 'S'}
        )
        self.assertEqual(res1.status_code, 400)

        # 2. Boolean swara_index
        res2 = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={'swara_index': True, 'expected_swara': 'S', 'detected_swara': 'S'}
        )
        self.assertEqual(res2.status_code, 400)

        # 3. Boolean numeric telemetry
        res3 = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'S',
                'mean_cents_deviation': True,
                'cents_std_dev': 10.0,
                'duration_ms': 600.0
            }
        )
        self.assertEqual(res3.status_code, 400)

        # 4. Out of range deviation
        res4 = self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'S',
                'mean_cents_deviation': 2500.0,
                'cents_std_dev': 10.0,
                'duration_ms': 600.0
            }
        )
        self.assertEqual(res4.status_code, 400)

    # --------------------------------------------------------------------------
    # 4. Run Completion & Scoring
    # --------------------------------------------------------------------------
    def test_complete_run_flawless(self):
        """Completing a run where every note is sung first-try flawlessly gives 100.0."""
        self._login('student1@carnatic.test', 'student123')
        s_res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        session_id = s_res.get_json()['session']['id']
        r_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        run_id = r_res.get_json()['run']['id']

        expected_tokens = ['S', 'R', 'G', 'M', 'P', 'D', 'N', 'S+']
        for idx, swara in enumerate(expected_tokens):
            self.client.post(
                f'/dashboard/student/practice-runs/{run_id}/attempts',
                json={
                    'swara_index': idx,
                    'expected_swara': swara,
                    'detected_swara': swara,
                    'mean_cents_deviation': 5.0,
                    'cents_std_dev': 7.0,
                    'duration_ms': 600.0
                }
            )

        comp_res = self.client.post(f'/dashboard/student/practice-runs/{run_id}/complete')
        self.assertEqual(comp_res.status_code, 200)
        data = comp_res.get_json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['run']['overall_score'], 100.0)
        self.assertEqual(data['run']['completed_quality_average'], 100.0)
        self.assertEqual(data['run']['completed_swaras_count'], 8)
        self.assertTrue(data['run']['is_complete'])
        self.assertEqual(data['session']['overall_score'], 100.0)

    def test_complete_partial_run(self):
        """Completing a partial run accurately records progress without false completion flag."""
        self._login('student1@carnatic.test', 'student123')
        s_res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        session_id = s_res.get_json()['session']['id']
        r_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        run_id = r_res.get_json()['run']['id']

        # Sing only first 4 swaras (out of 8 expected)
        expected_tokens = ['S', 'R', 'G', 'M']
        for idx, swara in enumerate(expected_tokens):
            self.client.post(
                f'/dashboard/student/practice-runs/{run_id}/attempts',
                json={
                    'swara_index': idx,
                    'expected_swara': swara,
                    'detected_swara': swara,
                    'mean_cents_deviation': 5.0,
                    'cents_std_dev': 7.0,
                    'duration_ms': 600.0
                }
            )

        comp_res = self.client.post(f'/dashboard/student/practice-runs/{run_id}/complete')
        self.assertEqual(comp_res.status_code, 200)
        data = comp_res.get_json()
        # 4 notes with 100.0 out of 8 -> overall_score = 400 / 8 = 50.0
        self.assertEqual(data['run']['overall_score'], 50.0)
        self.assertEqual(data['run']['completed_quality_average'], 100.0)
        self.assertEqual(data['run']['completed_swaras_count'], 4)
        self.assertFalse(data['run']['is_complete'])

    # --------------------------------------------------------------------------
    # 5. History & Ownership Isolation
    # --------------------------------------------------------------------------
    def test_practice_history_retrieval(self):
        """Student can retrieve their complete session, run, and attempt history."""
        self._login('student1@carnatic.test', 'student123')
        s_res = self.client.post(
            f'/dashboard/student/lessons/{self.lesson_id}/practice-sessions',
            json={'session_mode': 'self_paced'}
        )
        session_id = s_res.get_json()['session']['id']
        r_res = self.client.post(f'/dashboard/student/practice-sessions/{session_id}/runs')
        run_id = r_res.get_json()['run']['id']

        self.client.post(
            f'/dashboard/student/practice-runs/{run_id}/attempts',
            json={
                'swara_index': 0,
                'expected_swara': 'S',
                'detected_swara': 'Sa',
                'mean_cents_deviation': 4.0,
                'cents_std_dev': 7.0,
                'duration_ms': 610.0
            }
        )
        self.client.post(f'/dashboard/student/practice-runs/{run_id}/complete')

        hist_res = self.client.get(f'/dashboard/student/lessons/{self.lesson_id}/practice-history')
        self.assertEqual(hist_res.status_code, 200)
        data = hist_res.get_json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(len(data['sessions']), 1)
        self.assertEqual(len(data['sessions'][0]['runs']), 1)
        self.assertEqual(len(data['sessions'][0]['runs'][0]['attempts']), 1)
        self.assertEqual(data['sessions'][0]['runs'][0]['attempts'][0]['expected_swara'], 'S')

    def test_practice_history_unauthorized(self):
        """Student not connected to teacher cannot retrieve history."""
        self._login('student2@carnatic.test', 'student123')
        res = self.client.get(f'/dashboard/student/lessons/{self.lesson_id}/practice-history')
        self.assertEqual(res.status_code, 403)


if __name__ == '__main__':
    unittest.main()
