# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

from html import escape, unescape

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from frappe_webmail.signatures import (
	BANNER_WIDTH,
	DEFAULT_ACCENT,
	DEFAULT_BANNER_WIDTH,
	DEFAULT_FONT_SIZE,
	DEFAULT_LOGO_WIDTH,
	FONT_SIZE,
	LOGO_WIDTH,
	banner_src,
	clean_color,
	https_url,
	logo_src,
	mail_link,
)

# The pictures a banner or the signature's own logo may be: the ones every mail client shows, and NeoMail keeps (www/neomail.py)
BANNER_TYPES = ("image/png", "image/jpeg", "image/gif")

# The words of a template that are plain text, whatever they look like
FREE_TEXTS = ("disclaimer", "cta_label", "banner_description")


class EmailSignatureTemplate(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		from frappe_webmail.frappe_webmail.doctype.email_signature_social_link.email_signature_social_link import (
			EmailSignatureSocialLink,
		)
		from frappe_webmail.frappe_webmail.doctype.email_signature_template_role.email_signature_template_role import (
			EmailSignatureTemplateRole,
		)

		accent_color: DF.Color | None
		allow_personal: DF.Check
		applies_to: DF.Literal["Everyone", "Company", "Department", "User Group", "Role"]
		banner_description: DF.Data | None
		banner_image: DF.AttachImage | None
		banner_url: DF.Data | None
		banner_width: DF.Int
		company: DF.Link | None
		contact_email: DF.Data | None
		cta_label: DF.Data | None
		cta_url: DF.Data | None
		department: DF.Link | None
		disclaimer: DF.SmallText | None
		enabled: DF.Check
		font: DF.Literal["Arial", "Helvetica", "Verdana", "Georgia", "Tahoma", "Trebuchet MS", "Karla"]
		font_size: DF.Int
		layout: DF.Literal["Text only", "Logo left", "Logo above", "Logo centre", "Compact", "Photo left"]
		logo: DF.AttachImage | None
		logo_width: DF.Int
		roles: DF.TableMultiSelect[EmailSignatureTemplateRole]
		show_company_address: DF.Check
		show_company_name: DF.Check
		show_contact_icons: DF.Check
		show_department: DF.Check
		show_disclaimer: DF.Check
		show_email: DF.Check
		show_full_name: DF.Check
		show_job_title: DF.Check
		show_logo: DF.Check
		show_mobile: DF.Check
		show_phone: DF.Check
		show_photo: DF.Check
		show_social_links: DF.Check
		show_website: DF.Check
		social_links: DF.Table[EmailSignatureSocialLink]
		template_name: DF.Data
		user_group: DF.Link | None
	# end: auto-generated types

	def validate(self):
		self.keep_the_words()
		self.validate_scope()
		self.validate_look()
		self.validate_links()
		self.validate_contact_email()
		self.validate_logo()
		self.validate_banner()

	def keep_the_words(self):
		"""What a person writes between < and > (an address in the small print, most often) is kept, encoded, as the
		signature reads it back (signatures.py, unescape). Frappe's filter against markup, which runs after this,
		encoded what it does not know in Frappe 15; in Frappe 16 it deletes it, the address with it."""
		for field in FREE_TEXTS:
			written = self.get(field)
			if isinstance(written, str) and ("<" in written or ">" in written):
				self.set(field, escape(unescape(written), quote=False))

	def validate_scope(self):
		"""A template names what it applies to: a company, a department, a user group or roles (each role once); one for
		everyone names none of them. What the other kinds would name is cleared."""
		kind = self.applies_to
		if kind == "Company" and not self.company:
			frappe.throw(_("Choose the company this template applies to."))
		if kind == "Department" and not self.department:
			frappe.throw(_("Choose the department this template applies to."))
		if kind == "User Group" and not self.user_group:
			frappe.throw(_("Choose the user group this template applies to."))
		if kind == "Role":
			seen = set()
			kept = []
			for row in self.roles:
				if row.role and row.role not in seen:
					seen.add(row.role)
					kept.append(row)
			self.roles = kept
			if not self.roles:
				frappe.throw(_("Choose at least one role this template applies to."))
		if kind != "Company":
			self.company = None
		if kind != "Department":
			self.department = None
		if kind != "User Group":
			self.user_group = None
		if kind != "Role":
			self.roles = []

	def validate_look(self):
		"""The accent colour is written #rrggbb, the sizes are within the bounds that keep a signature readable. What the
		form leaves empty takes its default: the renderer would, but the document then says what is used."""
		if self.accent_color:
			accent = clean_color(self.accent_color)
			if not accent:
				frappe.throw(
					_("The accent colour must be written as #rrggbb, for example {0}.").format(DEFAULT_ACCENT)
				)
			self.accent_color = accent
		else:
			self.accent_color = DEFAULT_ACCENT

		self.font_size = cint(self.font_size) or DEFAULT_FONT_SIZE
		if not FONT_SIZE[0] <= self.font_size <= FONT_SIZE[1]:
			frappe.throw(_("The base font size must be between {0} and {1} pixels.").format(*FONT_SIZE))
		self.logo_width = cint(self.logo_width) or DEFAULT_LOGO_WIDTH
		if not LOGO_WIDTH[0] <= self.logo_width <= LOGO_WIDTH[1]:
			frappe.throw(_("The logo width must be between {0} and {1} pixels.").format(*LOGO_WIDTH))
		self.banner_width = cint(self.banner_width) or DEFAULT_BANNER_WIDTH
		if not BANNER_WIDTH[0] <= self.banner_width <= BANNER_WIDTH[1]:
			frappe.throw(_("The banner width must be between {0} and {1} pixels.").format(*BANNER_WIDTH))

	def validate_links(self):
		"""Only https:// addresses go into a signature (a link in a message that others read), and a call to action is
		a label with its address, never one without the other."""
		for row in self.social_links:
			url = https_url(row.url)
			if not url:
				frappe.throw(
					_("Row {0}: the address of a social link must start with https://").format(row.idx)
				)
			row.url = url

		self.cta_label = (self.cta_label or "").strip()
		if bool(self.cta_label) != bool((self.cta_url or "").strip()):
			frappe.throw(_("A call to action needs both its label and its address."))
		if self.cta_url:
			url = https_url(self.cta_url)
			if not url:
				frappe.throw(_("The address of the call to action must start with https://"))
			self.cta_url = url

	def validate_contact_email(self):
		"""The address the template gives everyone, when it gives one, is an e-mail address."""
		self.contact_email = (self.contact_email or "").strip() or None
		if self.contact_email and not mail_link(self.contact_email):
			frappe.throw(
				_("The address for everyone must be an e-mail address, for example {0}.").format(
					"hello@example.com"
				)
			)

	def validate_logo(self):
		"""The signature's own logo is, as the banner, a public picture of the instance's files (everyone who writes with
		the signature shows it) of a kind every mail client shows: never a vector file, which most of them leave out."""
		import mimetypes

		self.logo = (self.logo or "").strip() or None
		if not self.logo:
			return
		src = logo_src(self)
		if (
			not src
			or mimetypes.guess_type(src.split("?", 1)[0])[0] not in BANNER_TYPES
			or not _a_picture(src)
		):
			frappe.throw(
				_(
					"The signature logo must be a PNG, JPEG or GIF picture among this instance's public files (not private): everyone who writes with this signature shows it."
				)
			)

	def validate_banner(self):
		"""A banner is a public picture of the instance's files (every person who writes with the signature shows it,
		and a private file of a template is the System Manager's to read), of a kind every mail client shows, with words
		that say what it says (what a client shows in its place); its link, when it has one, is an https:// address."""
		import mimetypes

		self.banner_image = (self.banner_image or "").strip() or None
		self.banner_description = (self.banner_description or "").strip() or None
		self.banner_url = (self.banner_url or "").strip() or None
		if self.banner_url:
			url = https_url(self.banner_url)
			if not url:
				frappe.throw(_("The address of the banner's link must start with https://"))
			self.banner_url = url
		if not self.banner_image:
			return
		src = banner_src(self)
		if (
			not src
			or mimetypes.guess_type(src.split("?", 1)[0])[0] not in BANNER_TYPES
			or not _a_picture(src)
		):
			frappe.throw(
				_(
					"The banner must be a PNG, JPEG or GIF picture among this instance's public files (not private): everyone who writes with this signature shows it."
				)
			)
		if not self.banner_description:
			frappe.throw(
				_(
					"Say in a few words what the banner shows: it is what a recipient reads where the picture is not."
				)
			)


def _a_picture(src: str) -> bool:
	"""Whether the file of the instance at `src` is on the disk and a PNG, JPEG or GIF by its own first bytes (what mail
	clients show and NeoMail keeps: www/neomail.py), whatever its name says."""
	import os

	from frappe_webmail.signatures import _file_on_disk
	from frappe_webmail.www.neomail import _PICTURE_MAGIC

	path = _file_on_disk(src)
	if not path or not os.path.isfile(path):
		return False
	try:
		with open(path, "rb") as picture:
			return picture.read(16).startswith(_PICTURE_MAGIC)
	except OSError:
		return False
