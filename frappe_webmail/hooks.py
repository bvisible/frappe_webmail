app_name = "frappe_webmail"
app_title = "Frappe Webmail"
app_publisher = "Neoservice"
app_description = "Native webmail client for Frappe with IMAP/SMTP support"
app_email = "hello@neoservice.ai"
app_license = "mit"
app_icon = "mail"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
add_to_apps_screen = [
	{
		"name": "frappe_webmail",
		"logo": "/assets/frappe_webmail/images/webmail-icon.svg",
		"title": "Webmail",
		"route": "/app/webmail",
		"has_permission": "frappe_webmail.api.permission.has_app_permission",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
app_include_css = "/assets/frappe_webmail/js/frappe_webmail.css?v=60"
app_include_js = "/assets/frappe_webmail/js/frappe_webmail.bundle.iife.js?v=61"

# include js, css files in header of web template
# web_include_css = "/assets/frappe_webmail/css/frappe_webmail.css"
# web_include_js = "/assets/frappe_webmail/js/frappe_webmail.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "frappe_webmail/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "frappe_webmail/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "frappe_webmail.utils.jinja_methods",
# 	"filters": "frappe_webmail.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "frappe_webmail.install.before_install"
# after_install = "frappe_webmail.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "frappe_webmail.uninstall.before_uninstall"
# after_uninstall = "frappe_webmail.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "frappe_webmail.utils.before_app_install"
# after_app_install = "frappe_webmail.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "frappe_webmail.utils.before_app_uninstall"
# after_app_uninstall = "frappe_webmail.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "frappe_webmail.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

permission_query_conditions = {
	"Webmail Account": "frappe_webmail.frappe_webmail.doctype.webmail_account.webmail_account.get_permission_query_conditions",
	# Drafts are personal: without these two, the list showed every user's drafts (#431).
	"Email Draft": "frappe_webmail.frappe_webmail.doctype.email_draft.email_draft.get_permission_query_conditions",
	# A person's choices of the company signature (their photo, their mobile) are theirs and a System Manager's
	"Email Signature Preference": "frappe_webmail.frappe_webmail.doctype.email_signature_preference.email_signature_preference.get_permission_query_conditions",
	# A signature is its person's: the list shows the signatures its form opens (EmailSignature.has_permission).
	"Email Signature": "frappe_webmail.frappe_webmail.doctype.email_signature.email_signature.get_permission_query_conditions",
}

has_permission = {
	"Webmail Account": "frappe_webmail.frappe_webmail.doctype.webmail_account.webmail_account.has_permission",
	"Email Draft": "frappe_webmail.frappe_webmail.doctype.email_draft.email_draft.has_permission",
	"Email Signature Preference": "frappe_webmail.frappe_webmail.doctype.email_signature_preference.email_signature_preference.has_permission",
}

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# What NeoMail's facade remembers of a create (mailcraft_calendars, mailcraft_contacts, mailcraft_notes: the uid a client
# gave, for a week), so that a create sent again after its answer was lost finds what it made: not erased by
# frappe.clear_cache (a migrate, a deploy), which would make the resend a second contact, event or note.
# And the journal of the facade's states (mailcraft_changes: head, entries, views, digests, locks): erased, every state
# NeoMail kept is unknown and every mailbox is read again whole; `bench clear-cache` runs after each translation, deploy
# and migrate (15.11: one at 00:50 UTC on osiris made two of three mailboxes read again 50 s after they were read). Every
# key carries a TTL (30 days, a lock 120 s): kept, they cannot grow the cache.
# And the facade's tokens with their activity (mailcraft_jmap) and the tabs' answers (mailcraft_stream), 12 hours and 30
# days: erased, every open window was refused in the middle of its run (osiris, 16.12: up to 25 clear-cache an hour), so
# a whole run was rarely had and moved messages stayed listed (maintenance#4120). A token is still judged against its
# desk session or bearer token on every request: signing out ends it as before.
# And a message on its way (mailcraft_jmap): what was uploaded and the list that caps it (15 minutes), then the mark that
# says this person just filed it (an hour). A message goes in three requests; erased between two of them, it was held
# with "the server lost the message it was sent" (osiris, 24.12, twice). Each is erased once used, so that nothing is
# filed or sent twice.
persistent_cache_keys = [
	"mailcraft_event_uid:*",
	"mailcraft_card_uid:*",
	"mailcraft_note_uid:*",
	"mailcraft_jmap_changes*",
	"mailcraft_jmap_token:*",
	"mailcraft_jmap_active:*",
	"mailcraft_jmap_upload:*",
	"mailcraft_jmap_uploads:*",
	"mailcraft_jmap_filed:*",
	"neomail_stream:*",
]

doc_events = {
	"Email Signature": {
		"before_save": "frappe_webmail.frappe_webmail.doctype.email_signature.email_signature.before_save"
	},
	# A person deleted takes their choices of the company signature and their photo's copy with them, and what NeoMail
	# kept of their window (mailcraft_settings)
	"User": {
		"on_trash": [
			"frappe_webmail.frappe_webmail.doctype.email_signature_preference.email_signature_preference.on_user_trash",
			"frappe_webmail.mailcraft_settings.on_user_trash",
			"frappe_webmail.neomail_snooze.on_user_trash",
		]
	},
	# A mailbox deleted takes everybody's Safe Senders and Blocked Senders of it (mailcraft_settings), and the records of
	# what was put away in it (neomail_snooze)
	"Webmail Account": {
		"on_trash": [
			"frappe_webmail.mailcraft_settings.on_account_trash",
			"frappe_webmail.neomail_snooze.on_account_trash",
		],
		# and a mailbox renamed keeps what was put away in it (neomail_snooze)
		"after_rename": "frappe_webmail.neomail_snooze.on_account_rename",
	},
}

# Scheduled Tasks
# ---------------

# « Plus tard »: every minute, what NeoMail put away and is due comes back, one job per mailbox (neomail_snooze); one
# indexed read when nothing is due.
scheduler_events = {
	"cron": {
		"* * * * *": ["frappe_webmail.neomail_snooze.tick"],
	},
}

# scheduler_events = {
# 	"all": [
# 		"frappe_webmail.tasks.all"
# 	],
# 	"daily": [
# 		"frappe_webmail.tasks.daily"
# 	],
# 	"hourly": [
# 		"frappe_webmail.tasks.hourly"
# 	],
# 	"weekly": [
# 		"frappe_webmail.tasks.weekly"
# 	],
# 	"monthly": [
# 		"frappe_webmail.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "frappe_webmail.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "frappe_webmail.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "frappe_webmail.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["frappe_webmail.utils.before_request"]
# after_request = ["frappe_webmail.utils.after_request"]

# Job Events
# ----------
# before_job = ["frappe_webmail.utils.before_job"]
# after_job = ["frappe_webmail.utils.after_job"]

# User Data Protection
# --------------------

user_data_fields = [
	{
		"doctype": "Webmail Account",
		"filter_by": "user",
		"redact_fields": ["imap_password", "smtp_password"],
		"partial": 1,
	},
	{
		"doctype": "Email Signature",
		"filter_by": "user",
		"partial": 1,
	},
	{
		"doctype": "Email Signature Preference",
		"filter_by": "user",
		"partial": 1,
	},
	# Rules and lists are JSON, which a partial redaction leaves: the records go whole
	{
		"doctype": "NeoMail Setting",
		"filter_by": "user",
	},
	# What was put away and when it comes back
	{
		"doctype": "NeoMail Snooze",
		"filter_by": "user",
	},
]

# Authentication and authorization
# --------------------------------

# MailCraft's JMAP facade (mailcraft_jmap.py): a request to its five addresses carrying the Bearer token /neomail
# gave is made as that token's person; nothing else is touched.
auth_hooks = ["frappe_webmail.mailcraft_jmap.authenticate"]
# /neomail holds that token and the facade's answers hold mail: no cache keeps them. And a page of another origin
# that the site's configuration names (`mailcraft_jmap_cors_origins`, none by default) may call the facade.
after_request = ["frappe_webmail.mailcraft_jmap.no_store", "frappe_webmail.mailcraft_jmap.cors"]
# The desk's page /app/neomail is listed only where it is offered (/neomail can be opened, page/neomail/neomail.py).
extend_bootinfo = ["frappe_webmail.frappe_webmail.page.neomail.neomail.extend_bootinfo"]
# There, a load of the webmail's desk page (/app/webmail…) goes to /app/neomail (the desk's address is a website page).
# And the page someone who signed out lands on deletes NeoMail's copy of their mailboxes from the browser.
update_website_context = [
	"frappe_webmail.frappe_webmail.page.neomail.neomail.lead_to_neomail",
	"frappe_webmail.www.neomail.forget_on_sign_out",
]

# The company's administrator (Neoffice's Admin role) makes the company's signatures in the builder (signature_builder.py)
after_migrate = ["frappe_webmail.signature_builder.let_the_company_admin_write"]

# Automatically update python controller files with type annotations for this app.
export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Website Route Rules
# -------------------
# NeoMail's former address, while links to it may still exist; a 302, so that no browser keeps it.
website_redirects = [{"source": "/mailcraft", "target": "/neomail", "redirect_http_status": 302}]

# NeoMail is an application of the desk, not a page of the showcase: it stays open where the website is closed, an
# instance in maintenance (no showcase site) and an entry offer without a website (Neoffice Go, neoffice_theme's
# offer_gate), where the menu's « E-mail » led to a 404 (neoffice-maintenance#3300). Its former address too, so that
# its redirect still answers. The page signs a visitor in and refuses a portal account (www/neomail.py). The webmail
# needs nothing: an application mounted by a route rule stays open by itself. Read by frappe's
# website_route_stays_open (frappe/website/path_resolver.py).
website_maintenance_open_routes = ["neomail", "mailcraft"]

website_route_rules = [
	{"from_route": "/webmail", "to_route": "webmail"},
	{"from_route": "/webmail/<path:app_path>", "to_route": "webmail"},
]

# « Mon espace » (neoffice_theme's day summary) says when the reader's own mailboxes wait for them, and opens « My mail »
neoffice_day_summary = ["frappe_webmail.mail_team.day_summary"]
