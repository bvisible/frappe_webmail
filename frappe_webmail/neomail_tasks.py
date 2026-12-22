# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""
Give an e-mail as a task between colleagues from NeoMail, in the desk's page /app/neomail (neoffice-apps,
docs/neomail-desk-menu-contract.md). NeoMail hands the page a message by its mailbox and its JMAP email id alone
(`mailcraft:task`, where the handover says `tasks: true`, `offered`); the page opens the desk's drawer of the tasks beside
it (neoffice_theme, public/js/tasks/door.js, `neoTasks.mail`), where the person gives it to a colleague, to Nora or to
themself. The drawer names a mailbox by its record and shows whose message it is: `about` says both, from the message's
headers, never its text.

Offered where the theme's tasks are ready and to the desk's people (the condition that puts them in the desk's boot). Who
may read a message is the webmail's rule for its mailbox (webmail_api.get_account: owned or shared with the person,
another's answered as one that does not exist), on the page's session with its CSRF token, as the page's other calls.
"""

from email.utils import getaddresses

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit


def _ready():
	"""Whether this site has the tasks between colleagues: the theme installed, one that has them, its fields migrated."""
	if "neoffice_theme" not in frappe.get_installed_apps():
		return False
	try:
		return bool(frappe.get_attr("neoffice_theme.tasks.ready")())
	except (ImportError, AttributeError):
		# A theme older than the tasks
		return False


def offered(user=None):
	"""Whether `user` (the session's) can give a message as a task: one of the desk's people for whom the page
	/app/neomail is offered, on a site that has the tasks."""
	from frappe_webmail.frappe_webmail.page.neomail import neomail as desk

	return desk.in_desk_for(user) and _ready()


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=60, seconds=60)
def about(account=None, email=None):
	"""The message of the mailbox `account` (its address, as NeoMail names it) whose JMAP email id is `email`, as the
	desk's drawer of the tasks takes it: {account (the mailbox's record), email, box (its address), subject, from (the
	sender's name, else their address)}, the last two read from its headers and empty when it has none."""
	from frappe_webmail import mailcraft_jmap as jmap
	from frappe_webmail import neomail_share
	from frappe_webmail import webmail_api as webmail
	from frappe_webmail.frappe_webmail.page.neomail import neomail as desk
	from frappe_webmail.www import neomail

	if not desk.in_desk():
		raise frappe.PageDoesNotExistError
	jmap.page_request_only()
	neomail.desk_people_only()
	jmap.csrf_token_required()
	if not offered():
		frappe.throw(_("The tasks are not open for you."), frappe.PermissionError)
	mailbox = webmail.get_account(desk._mailbox_name(account))
	message = neomail_share._message(mailbox, email, headers_only=True)
	name, address = next(iter(getaddresses([str(message.get("from") or "")])), ("", ""))
	return {
		"account": mailbox.name,
		"email": email,
		"box": mailbox.email,
		"subject": str(message.get("subject") or "").strip(),
		"from": name.strip() or address.strip(),
	}
