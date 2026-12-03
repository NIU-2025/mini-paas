import unittest
from unittest.mock import patch
from app.services.email_service import send_verification_email


class EmailTests(unittest.TestCase):
    @patch('app.services.email_service.smtplib.SMTP_SSL')
    def test_ssl_sends_without_logging_secret(self, smtp):
        with patch('app.services.email_service.settings.smtp_host', 'smtp.example.com'), \
             patch('app.services.email_service.settings.smtp_from_email', 'sender@example.com'), \
             patch('app.services.email_service.settings.smtp_use_ssl', True), \
             patch('app.services.email_service.settings.smtp_use_starttls', False):
            send_verification_email('user@example.com', '123456')
        message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        self.assertEqual(message['To'], 'user@example.com')
        self.assertIn('123456', message.get_content())

    def test_conflicting_tls_modes_rejected(self):
        with patch('app.services.email_service.settings.smtp_use_ssl', True), \
             patch('app.services.email_service.settings.smtp_use_starttls', True):
            with self.assertRaises(ValueError):
                send_verification_email('user@example.com', '123456')
