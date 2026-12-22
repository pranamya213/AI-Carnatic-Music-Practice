import unittest
from app import create_app
from app.extensions import db
from app.models.user import User
from flask_wtf.csrf import generate_csrf

class TestCSRFProtection(unittest.TestCase):
    def setUp(self):
        # Create test app with CSRF protection explicitly ENABLED
        self.app = create_app('testing')
        self.app.config['WTF_CSRF_ENABLED'] = True
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            self.user = User(name='Test User', email='test@carnatic.test', role='student')
            self.user.set_password('pass123')
            db.session.add(self.user)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _get_csrf_token(self):
        """Generates a valid CSRF token inside an active client context."""
        with self.client:
            # Load login page to initialize CSRF session cookie
            self.client.get('/auth/login')
            with self.app.test_request_context():
                return generate_csrf()

    def test_state_changing_post_without_csrf_is_rejected(self):
        """A POST request without CSRF token is rejected with HTTP 400 Bad Request."""
        res = self.client.post('/auth/login', data={
            'email': 'test@carnatic.test',
            'password': 'pass123'
        })
        self.assertEqual(res.status_code, 400)
        self.assertIn(b'CSRF', res.data)

    def test_form_post_with_valid_csrf_token_is_accepted(self):
        """A POST request with valid hidden form csrf_token is accepted (HTTP 302 or 200)."""
        with self.client:
            self.client.get('/auth/login')
            with self.app.test_request_context():
                token = generate_csrf()

            res = self.client.post('/auth/login', data={
                'email': 'test@carnatic.test',
                'password': 'pass123',
                'csrf_token': token
            })
            # Successfully authenticated and redirected to student dashboard
            self.assertEqual(res.status_code, 302)

    def test_json_post_with_valid_header_is_accepted(self):
        """A POST request with valid X-CSRFToken header passes CSRF validation."""
        with self.client:
            self.client.get('/auth/login')
            with self.app.test_request_context():
                token = generate_csrf()

            # Attempt a JSON endpoint with header
            res = self.client.post(
                '/dashboard/student/lessons/999/practice-sessions',
                headers={'X-CSRFToken': token, 'Content-Type': 'application/json'},
                json={'session_mode': 'self_paced'}
            )
            # Not 400 CSRF failure; passes CSRF filter (e.g. 302 login redirect or 401/404)
            self.assertNotEqual(res.status_code, 400)

    def test_json_post_without_header_is_rejected(self):
        """A JSON POST request without X-CSRFToken header is rejected with HTTP 400."""
        res = self.client.post(
            '/dashboard/student/lessons/999/practice-sessions',
            headers={'Content-Type': 'application/json'},
            json={'session_mode': 'self_paced'}
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn(b'CSRF', res.data)

if __name__ == '__main__':
    unittest.main()
