import os
import unittest
import tempfile
import shutil
from app import create_app
from app.extensions import db
from app.models.user import User
from app.models.lesson import Lesson
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_session import PracticeSession

class TestPracticeAttemptDeletion(unittest.TestCase):
    def setUp(self):
        self.app = create_app('testing')
        self.test_upload_dir = tempfile.mkdtemp()
        self.app.config['UPLOAD_FOLDER'] = self.test_upload_dir
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Create teacher, student1, student2, admin
            self.teacher = User(name='teacher1', email='teacher1@test.com', role='teacher')
            self.teacher.set_password('pass123')
            self.student1 = User(name='student1', email='student1@test.com', role='student')
            self.student1.set_password('pass123')
            self.student2 = User(name='student2', email='student2@test.com', role='student')
            self.student2.set_password('pass123')
            self.admin = User(name='admin1', email='admin1@test.com', role='admin')
            self.admin.set_password('pass123')

            self.student1.teachers.append(self.teacher)
            self.student2.teachers.append(self.teacher)

            db.session.add_all([self.teacher, self.student1, self.student2, self.admin])
            db.session.commit()

            # Create 2 lessons
            self.lesson1 = Lesson(
                teacher_id=self.teacher.id,
                title='Varnam 1',
                raga='Mayamalavagowla',
                shruti='C',
                tala='Adi',
                laya='Madhyama',
                expected_swara_sequence='S R1 G3 M1 P D1 N3 S+',
                reference_audio_filename='ref_teacher_lesson_1.wav'
            )
            self.lesson2 = Lesson(
                teacher_id=self.teacher.id,
                title='Varnam 2',
                raga='Shankarabharanam',
                shruti='C',
                tala='Adi',
                laya='Madhyama',
                expected_swara_sequence='S R2 G3 M1 P D2 N3 S+',
                reference_audio_filename='ref_teacher_lesson_2.wav'
            )
            db.session.add_all([self.lesson1, self.lesson2])
            db.session.commit()

            # Create teacher reference files on disk in UPLOAD_FOLDER
            os.makedirs(self.test_upload_dir, exist_ok=True)
            with open(os.path.join(self.test_upload_dir, 'ref_teacher_lesson_1.wav'), 'wb') as f:
                f.write(b'TEACHER_REF_AUDIO_1')
            with open(os.path.join(self.test_upload_dir, 'ref_teacher_lesson_2.wav'), 'wb') as f:
                f.write(b'TEACHER_REF_AUDIO_2')

            # Create interactive practice session for student1 to verify separation
            self.session1 = PracticeSession(
                lesson_id=self.lesson1.id,
                student_id=self.student1.id,
                session_mode='self_paced',
                total_expected_swaras=8,
                completed_swaras_count=8,
                overall_score=95.0
            )
            db.session.add(self.session1)
            db.session.commit()

            # Store IDs for clean test isolation
            self.t_id = self.teacher.id
            self.s1_id = self.student1.id
            self.s2_id = self.student2.id
            self.admin_id = self.admin.id
            self.l1_id = self.lesson1.id
            self.l2_id = self.lesson2.id
            self.sess1_id = self.session1.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        if os.path.exists(self.test_upload_dir):
            shutil.rmtree(self.test_upload_dir)

    def _login(self, email, password='pass123'):
        return self.client.post('/auth/login', data={'email': email, 'password': password}, follow_redirects=True)

    def _logout(self):
        return self.client.get('/auth/logout', follow_redirects=True)

    def _create_attempt_with_files(self, student_id, lesson_id, attempt_suffix='1'):
        practice_dir = os.path.join(self.test_upload_dir, 'practice')
        comp_dir = os.path.join(practice_dir, 'comparison')
        os.makedirs(comp_dir, exist_ok=True)

        audio_name = f'attempt_{student_id}_{lesson_id}_{attempt_suffix}.wav'
        json_name = f'comparison/comparison_attempt_{attempt_suffix}.json'
        png_name = f'comparison/comparison_attempt_{attempt_suffix}.png'

        audio_path = os.path.join(practice_dir, audio_name)
        json_path = os.path.join(practice_dir, 'comparison', f'comparison_attempt_{attempt_suffix}.json')
        png_path = os.path.join(practice_dir, 'comparison', f'comparison_attempt_{attempt_suffix}.png')

        with open(audio_path, 'wb') as f:
            f.write(b'STUDENT_AUDIO_DATA')
        with open(json_path, 'w', encoding='utf-8') as f:
            f.write('{"data": 123}')
        with open(png_path, 'wb') as f:
            f.write(b'PNG_IMAGE_DATA')

        with self.app.app_context():
            attempt = PracticeAttempt(
                lesson_id=lesson_id,
                student_id=student_id,
                practice_audio_filename=audio_name,
                comparison_data_filename=json_name,
                comparison_plot_filename=png_name,
                practice_audio_processing_status='Ready',
                comparison_status='Ready'
            )
            db.session.add(attempt)
            db.session.commit()
            return attempt.id, audio_path, json_path, png_path

    def test_student_successfully_deletes_own_attempt(self):
        """Student 1 can delete their own uploaded practice attempt and its physical files."""
        att_id, a_path, j_path, p_path = self._create_attempt_with_files(self.s1_id, self.l1_id, '101')
        self.assertTrue(os.path.exists(a_path))
        self.assertTrue(os.path.exists(j_path))
        self.assertTrue(os.path.exists(p_path))

        self._login('student1@test.com')
        res = self.client.post(f'/dashboard/student/lessons/{self.l1_id}/practice-attempts/{att_id}/delete', follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        # Confirm files were deleted from disk
        self.assertFalse(os.path.exists(a_path))
        self.assertFalse(os.path.exists(j_path))
        self.assertFalse(os.path.exists(p_path))

        # Confirm DB record is removed
        with self.app.app_context():
            deleted_att = PracticeAttempt.query.get(att_id)
            self.assertIsNone(deleted_att)

    def test_student_cannot_delete_another_students_attempt(self):
        """Student 2 cannot delete Student 1's practice attempt."""
        att_id, a_path, j_path, p_path = self._create_attempt_with_files(self.s1_id, self.l1_id, '102')

        self._login('student2@test.com')
        res = self.client.post(f'/dashboard/student/lessons/{self.l1_id}/practice-attempts/{att_id}/delete', follow_redirects=True)
        self.assertEqual(res.status_code, 403)

        # Confirm files still exist
        self.assertTrue(os.path.exists(a_path))
        self.assertTrue(os.path.exists(j_path))
        self.assertTrue(os.path.exists(p_path))

        # Confirm DB record still exists
        with self.app.app_context():
            self.assertIsNotNone(PracticeAttempt.query.get(att_id))

    def test_student_cannot_delete_attempt_with_mismatched_lesson_id(self):
        """URL lesson_id mismatch returns 403."""
        att_id, a_path, j_path, p_path = self._create_attempt_with_files(self.s1_id, self.l1_id, '103')

        self._login('student1@test.com')
        # Attempting to delete using lesson 2 in URL while attempt belongs to lesson 1
        res = self.client.post(f'/dashboard/student/lessons/{self.l2_id}/practice-attempts/{att_id}/delete', follow_redirects=True)
        self.assertEqual(res.status_code, 403)

        # Confirm files and record still exist
        self.assertTrue(os.path.exists(a_path))
        with self.app.app_context():
            self.assertIsNotNone(PracticeAttempt.query.get(att_id))

    def test_teacher_and_admin_cannot_use_student_deletion_endpoint(self):
        """Teacher and admin roles cannot use the student-role deletion endpoint."""
        att_id, a_path, j_path, p_path = self._create_attempt_with_files(self.s1_id, self.l1_id, '104')

        # Teacher test
        self._login('teacher1@test.com')
        res1 = self.client.post(f'/dashboard/student/lessons/{self.l1_id}/practice-attempts/{att_id}/delete', follow_redirects=True)
        self.assertEqual(res1.status_code, 403)

        # Admin test
        self._login('admin1@test.com')
        res2 = self.client.post(f'/dashboard/student/lessons/{self.l1_id}/practice-attempts/{att_id}/delete', follow_redirects=True)
        self.assertEqual(res2.status_code, 403)

        # Confirm files and record still exist
        self.assertTrue(os.path.exists(a_path))
        with self.app.app_context():
            self.assertIsNotNone(PracticeAttempt.query.get(att_id))

    def test_missing_associated_files_handled_safely(self):
        """If files were already removed or missing on disk, DB record is safely deleted without 500 error."""
        with self.app.app_context():
            attempt = PracticeAttempt(
                lesson_id=self.l1_id,
                student_id=self.s1_id,
                practice_audio_filename='non_existent_file.wav',
                comparison_data_filename='comparison/non_existent.json',
                comparison_plot_filename='comparison/non_existent.png',
                practice_audio_processing_status='Failed'
            )
            db.session.add(attempt)
            db.session.commit()
            att_id = attempt.id

        self._login('student1@test.com')
        res = self.client.post(f'/dashboard/student/lessons/{self.l1_id}/practice-attempts/{att_id}/delete', follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        with self.app.app_context():
            self.assertIsNone(PracticeAttempt.query.get(att_id))

    def test_teacher_reference_audio_and_interactive_history_untouched(self):
        """Deleting a student practice attempt never affects teacher reference audio or interactive practice history."""
        att_id, a_path, j_path, p_path = self._create_attempt_with_files(self.s1_id, self.l1_id, '105')

        t_ref_path = os.path.join(self.test_upload_dir, 'ref_teacher_lesson_1.wav')
        self.assertTrue(os.path.exists(t_ref_path))

        self._login('student1@test.com')
        res = self.client.post(f'/dashboard/student/lessons/{self.l1_id}/practice-attempts/{att_id}/delete', follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        # Teacher reference file still exists with intact content
        self.assertTrue(os.path.exists(t_ref_path))
        with open(t_ref_path, 'rb') as f:
            self.assertEqual(f.read(), b'TEACHER_REF_AUDIO_1')

        # Interactive practice session still exists
        with self.app.app_context():
            sess = PracticeSession.query.get(self.sess1_id)
            self.assertIsNotNone(sess)
            self.assertEqual(sess.overall_score, 95.0)

if __name__ == '__main__':
    unittest.main()
