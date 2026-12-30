# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""Give a message as a task from NeoMail (neomail_tasks.py): where it is offered, what the desk is told of the message,
and to whom. The server's mail and the theme's tasks are stood in for: nothing reaches a mailbox.

Run with:
    bench --site prodclone.local run-tests --app frappe_webmail --module frappe_webmail.tests.test_neomail_tasks
"""

from email.message import EmailMessage
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from frappe_webmail import neomail_tasks as given
from frappe_webmail.frappe_webmail.page.neomail import neomail as desk

STAFF = "webmail_neomail_tasks_staff@example.com"
PORTAL = "webmail_neomail_tasks_portal@example.com"
MAILBOX = "webmail_neomail_tasks_box@webmail.test"
# The mailbox's record has a name that is not its address, as one renamed by hand: the tasks are told the record
RECORD = "webmail-neomail-tasks-box"
OTHER = "webmail_neomail_tasks_other@webmail.test"
EMAIL_ID = "E7V31ZSU5CT1g"


def _make_user(email, desk_user):
	if frappe.db.exists("User", email):
		return
	user = frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
	)
	if desk_user:
		user.append("roles", {"role": "Blogger"})
	else:
		user.user_type = "Website User"
	user.insert(ignore_permissions=True)


def _make_mailbox(email, user, name=None):
	if frappe.db.exists("Webmail Account", {"email": email}):
		return
	frappe.get_doc(
		{
			"doctype": "Webmail Account",
			"email": email,
			"user": user,
			"sender_name": "Tasks Box",
			"auth_type": "Password",
			"imap_host": "imap.test.local",
			"imap_password": "x",
			"smtp_host": "smtp.test.local",
			"smtp_password": "x",
			"enabled": 1,
		}
	).insert(ignore_permissions=True, set_name=name)


def _mail(**headers):
	message = EmailMessage()
	for name, value in {
		"Subject": "Fuite sous l'évier",
		"From": "Grace Hopper <grace@example.org>",
		"To": MAILBOX,
		**{key.capitalize(): value for key, value in headers.items()},
	}.items():
		if value is not None:
			message[name] = value
	message.set_content("Bonjour,\nmon code est le 4312.")
	return message.as_bytes()


class TestNeomailTasks(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		_make_user(STAFF, desk_user=True)
		_make_user(PORTAL, desk_user=False)
		_make_mailbox(MAILBOX, STAFF, name=RECORD)
		_make_mailbox(OTHER, "Administrator")

	def setUp(self):
		self.sent = {}
		for started in (
			patch.dict(frappe.local.conf, {"neomail_disabled": 0}),
			patch("frappe_webmail.www.neomail.build_installed", return_value=True),
			patch("frappe.get_request_header", side_effect=self._header),
		):
			started.start()
			self.addCleanup(started.stop)
		source = patch("frappe_webmail.mailcraft_jmap._source", return_value=_mail())
		self.read = source.start()
		self.addCleanup(source.stop)
		frappe.set_user(STAFF)
		self.addCleanup(frappe.set_user, "Administrator")

	def _header(self, key, default=None):
		if key in self.sent:
			return self.sent[key]
		if key == "X-Frappe-CSRF-Token":
			return frappe.sessions.get_csrf_token()
		return default

	def test_it_is_offered_where_the_theme_s_tasks_are_ready_and_to_the_desk_s_people_only(self):
		with patch.object(given, "_ready", return_value=True):
			self.assertTrue(given.offered(STAFF))
			self.assertFalse(given.offered(PORTAL))
			self.assertFalse(given.offered("Guest"))
			self.assertIs(desk.hand_over()["host"].get("tasks"), True)
		with patch.object(given, "_ready", return_value=False):
			self.assertFalse(given.offered(STAFF))
			self.assertNotIn("tasks", desk.hand_over()["host"])

	def test_a_site_without_the_theme_or_with_a_theme_before_the_tasks_offers_nothing(self):
		with patch.object(frappe, "get_installed_apps", return_value=["frappe", "frappe_webmail"]):
			self.assertFalse(given._ready())
		with (
			patch.object(frappe, "get_installed_apps", return_value=["frappe", "neoffice_theme"]),
			patch.object(frappe, "get_attr", side_effect=ImportError("neoffice_theme.tasks")),
		):
			self.assertFalse(given._ready())

	def test_what_fails_in_offering_it_never_keeps_neomail_from_opening(self):
		with (
			patch.object(given, "offered", side_effect=RuntimeError("the tasks moved")),
			patch.object(frappe, "log_error") as logged,
		):
			handed = desk.hand_over()
		self.assertNotIn("tasks", handed["host"])
		self.assertTrue(handed["build_url"])
		self.assertTrue(logged.called)

	def test_the_desk_is_told_the_mailbox_s_record_and_whose_message_it_is_and_nothing_of_its_text(self):
		with patch.object(given, "_ready", return_value=True):
			said = given.about(account=MAILBOX, email=EMAIL_ID)
		self.assertEqual(
			said,
			{
				"account": RECORD,
				"email": EMAIL_ID,
				"box": MAILBOX,
				"subject": "Fuite sous l'évier",
				"from": "Grace Hopper",
			},
		)
		self.assertNotIn("4312", frappe.as_json(said))
		self.assertEqual(self.read.call_args.args[0].name, RECORD)
		self.assertEqual(self.read.call_args.args[1], EMAIL_ID)

	def test_a_sender_without_a_name_is_said_by_their_address_and_an_encoded_one_is_read(self):
		with patch.object(given, "_ready", return_value=True):
			for header, name in (
				("grace@example.org", "grace@example.org"),
				('"Hopper, Grace" <grace@example.org>', "Hopper, Grace"),
				("=?utf-8?q?C=C3=A9line_Favre?= <celine@example.org>", "Céline Favre"),
				(None, ""),
			):
				raw = _mail(**{"from": header})
				self.read.return_value = raw
				self.assertEqual(given.about(account=MAILBOX, email=EMAIL_ID)["from"], name, header)
			self.read.return_value = _mail(subject=None)
			self.assertEqual(given.about(account=MAILBOX, email=EMAIL_ID)["subject"], "")

	def test_another_s_mailbox_and_a_missing_one_are_answered_alike_and_no_mail_is_read(self):
		said = []
		with patch.object(given, "_ready", return_value=True):
			for account in (OTHER, "webmail_neomail_nobody@webmail.test"):
				with self.assertRaises(frappe.ValidationError) as caught:
					given.about(account=account, email=EMAIL_ID)
				said.append(str(caught.exception))
			with self.assertRaises(frappe.ValidationError, msg="an id that is no message's"):
				given.about(account=MAILBOX, email="F-inbox")
		self.assertEqual(said[0], said[1])
		self.read.assert_not_called()

	def test_only_the_page_asks_it_and_only_where_it_is_offered(self):
		# QUERY: the reading that carries a body, which Frappe 16 opens with every GET. Nothing that writes.
		allowed = set(frappe.allowed_http_methods_for_whitelisted_func[given.about])
		self.assertIn("GET", allowed)
		self.assertLessEqual(allowed, {"GET", "QUERY"})
		with patch.object(given, "_ready", return_value=False), self.assertRaises(frappe.PermissionError):
			given.about(account=MAILBOX, email=EMAIL_ID)
		with patch.object(given, "_ready", return_value=True):
			self.sent = {"X-Frappe-CSRF-Token": None}
			with self.assertRaises(frappe.CSRFTokenError):
				given.about(account=MAILBOX, email=EMAIL_ID)
			for authorization in ("Bearer something", "token api-key:api-secret"):
				self.sent = {"Authorization": authorization}
				with self.assertRaises(frappe.PermissionError, msg=authorization):
					given.about(account=MAILBOX, email=EMAIL_ID)
			self.sent = {}
			with patch.dict(frappe.local.conf, {"neomail_disabled": 1}):
				with self.assertRaises(frappe.PageDoesNotExistError):
					given.about(account=MAILBOX, email=EMAIL_ID)
			frappe.set_user(PORTAL)
			with self.assertRaises(frappe.PermissionError):
				given.about(account=MAILBOX, email=EMAIL_ID)
		self.read.assert_not_called()
