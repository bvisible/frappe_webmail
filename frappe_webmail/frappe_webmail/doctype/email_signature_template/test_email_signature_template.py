# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""Email Signature Template: what a manager may save. How a template is written and which one applies are tested in
frappe_webmail/tests/test_signatures.py.

Run with:
    bench --site prodclone.local run-tests --app frappe_webmail --module frappe_webmail.frappe_webmail.doctype.email_signature_template.test_email_signature_template
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import cint

from frappe_webmail import signatures
from frappe_webmail.tests import one_of_erpnext

PREFIX = "zz-signature-test"
# Roles that ordinary people, portal users or visitors hold: never one that reads or writes the templates
BROAD_ROLES = {"All", "Guest", "Desk User", "Website User", "Employee", "Employee Self Service"}
# The test runner makes test records for every DocType a template links to: a site without ERPNext (the CI's) has neither
# of these, and the tests that need them skip there.
test_ignore = ["Company", "Department"]


class TestEmailSignatureTemplate(FrappeTestCase):
	def make(self, **values):
		"""A template as a manager's form would send it, not yet saved."""
		return frappe.get_doc(
			{
				"doctype": "Email Signature Template",
				"template_name": f"{PREFIX}-{frappe.generate_hash(length=8)}",
				"applies_to": "Everyone",
				"layout": "Text only",
			}
			| values
		)

	def saved(self, **values):
		doc = self.make(**values).insert(ignore_permissions=True)
		self.addCleanup(
			frappe.delete_doc, "Email Signature Template", doc.name, force=True, ignore_permissions=True
		)
		return doc

	def test_a_new_template_has_the_defaults_of_the_form(self):
		doc = self.saved()
		self.assertEqual(doc.enabled, 1)
		self.assertEqual((doc.font, doc.font_size, doc.logo_width), ("Arial", 13, 120))
		self.assertEqual(
			(doc.banner_width, doc.banner_image), (signatures.DEFAULT_BANNER_WIDTH, None), "no banner"
		)
		self.assertEqual(doc.accent_color, signatures.DEFAULT_ACCENT)
		self.assertEqual(doc.allow_personal, 0, "people do not keep their own signature unless it is said")
		self.assertEqual(
			{name: doc.get(name) for name in signatures.SWITCHES},
			signatures.SWITCHES,
			"what the form shows is what the renderer takes when nothing is said",
		)

	def test_the_choices_of_the_form_are_the_ones_the_renderer_knows(self):
		meta = frappe.get_meta("Email Signature Template")
		self.assertEqual(meta.get_field("layout").options.split("\n"), list(signatures.LAYOUTS))
		self.assertEqual(meta.get_field("font").options.split("\n"), list(signatures.FONTS))
		self.assertEqual(
			frappe.get_meta("Email Signature Social Link").get_field("network").options.split("\n"),
			list(signatures.NETWORKS),
		)
		self.assertEqual(set(meta.get_field("applies_to").options.split("\n")), set(signatures.RANK))
		self.assertEqual(meta.get_field("social_links").options, "Email Signature Social Link")
		self.assertEqual(meta.get_field("company").options, "Company")
		self.assertEqual(meta.get_field("department").options, "Department")
		self.assertEqual(meta.get_field("accent_color").fieldtype, "Color")
		self.assertEqual(meta.get_field("disclaimer").fieldtype, "Small Text")
		self.assertEqual(meta.get_field("preview_html").fieldtype, "HTML")

	def test_the_accent_colour_is_written_rrggbb(self):
		self.assertEqual(self.saved(accent_color="#AA3300").accent_color, "#aa3300", "kept in lower case")
		self.assertEqual(
			self.saved(accent_color="").accent_color, signatures.DEFAULT_ACCENT, "none: the default"
		)
		for bad in ("red", "#fff", "#12345g", "#1234567", "aa3300", "#aa3300;position:fixed", "rgb(1,2,3)"):
			with self.assertRaises(frappe.ValidationError, msg=bad):
				self.make(accent_color=bad).insert(ignore_permissions=True)

	def test_the_sizes_are_kept_between_their_bounds(self):
		for field, low, high in (("font_size", 11, 16), ("logo_width", 60, 240), ("banner_width", 200, 600)):
			self.assertEqual(self.saved(**{field: low}).get(field), low)
			self.assertEqual(self.saved(**{field: high}).get(field), high)
			for out in (low - 1, high + 1, -5):
				with self.assertRaises(frappe.ValidationError, msg=f"{field}: {out}"):
					self.make(**{field: out}).insert(ignore_permissions=True)
		self.assertEqual(self.saved(font_size=0, logo_width=0).font_size, 13, "left empty: the default")
		self.assertEqual(self.saved(banner_width=0).banner_width, 400, "left empty: the default")

	def test_a_template_for_a_company_or_a_department_names_it(self):
		company = one_of_erpnext("Company")
		department = one_of_erpnext("Department", {"is_group": 0})
		if not (company and department):
			self.skipTest("this site has no company or department")
		# Said empty: a Link called company that is left out takes the site's default company
		with self.assertRaises(frappe.ValidationError):
			self.make(applies_to="Company", company="").insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			self.make(applies_to="Department", department="").insert(ignore_permissions=True)
		# It names only what it applies to
		by_company = self.saved(applies_to="Company", company=company, department=department)
		self.assertEqual((by_company.company, by_company.department), (company, None))
		by_department = self.saved(applies_to="Department", company=company, department=department)
		self.assertEqual((by_department.company, by_department.department), (None, department))
		everyone = self.saved(applies_to="Everyone", company=company, department=department)
		self.assertEqual((everyone.company, everyone.department), (None, None))

	def test_a_name_is_taken_once(self):
		first = self.saved()
		with self.assertRaises(frappe.DuplicateEntryError):
			self.make(template_name=first.template_name).insert(ignore_permissions=True)

	def test_a_social_link_is_an_https_address_of_a_known_network(self):
		doc = self.saved(
			social_links=[
				{"network": "LinkedIn", "url": " https://www.linkedin.com/company/example "},
				{"network": "YouTube", "url": "https://youtube.example.com/example"},
			]
		)
		self.assertEqual(
			[(row.network, row.url) for row in doc.social_links],
			[
				("LinkedIn", "https://www.linkedin.com/company/example"),
				("YouTube", "https://youtube.example.com/example"),
			],
		)
		for bad in (
			"http://www.linkedin.com/company/example",
			"javascript:alert(1)",
			"//www.linkedin.com/company/example",
			"www.linkedin.com/company/example",
			"https://",
			'https://example.com/"x',
		):
			with self.assertRaises(frappe.ValidationError, msg=bad):
				self.make(social_links=[{"network": "LinkedIn", "url": bad}]).insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			self.make(social_links=[{"network": "Myspace", "url": "https://myspace.example.com"}]).insert(
				ignore_permissions=True
			)

	def test_a_call_to_action_is_a_label_with_an_https_address(self):
		doc = self.saved(cta_label=" Book a call ", cta_url="https://example.com/book")
		self.assertEqual((doc.cta_label, doc.cta_url), ("Book a call", "https://example.com/book"))
		self.assertEqual(self.saved().cta_url, None, "optional")
		for values in (
			{"cta_label": "Book a call"},
			{"cta_url": "https://example.com/book"},
			{"cta_label": "Book a call", "cta_url": "http://example.com/book"},
			{"cta_label": "Book a call", "cta_url": "javascript:alert(1)"},
		):
			with self.assertRaises(frappe.ValidationError, msg=str(values)):
				self.make(**values).insert(ignore_permissions=True)

	def test_the_free_text_is_shown_as_it_was_written(self):
		"""What looks like markup is encoded in the saved field (keep_the_words: Frappe 16's own filter, kept on these
		fields as the desk's lists and reports may draw them, would delete it); the signature reads it back as written,
		and encodes it once when it draws it."""
		meta = frappe.get_meta("Email Signature Template")
		for field in ("disclaimer", "cta_label"):
			self.assertFalse(meta.get_field(field).ignore_xss_filter, field)
		disclaimer = "Reply to <legal@example.com> & partners: <b>never</b> by e-mail."
		doc = self.saved(
			show_disclaimer=1,
			disclaimer=disclaimer,
			cta_label="Pay <now> & save",
			cta_url="https://example.com/pay",
		)
		stored = frappe.db.get_value(doc.doctype, doc.name, ["disclaimer", "cta_label"], as_dict=True)
		self.assertNotIn("<legal", stored.disclaimer, "encoded, for the desk's lists and reports")
		self.assertNotIn("<now>", stored.cta_label)
		nobody = frappe._dict(
			name="", job_title="", department="", phone="", mobile="", email="", company_name=""
		)
		result = signatures.render_person(frappe.get_doc("Email Signature Template", doc.name), nobody)
		html = result["html"]
		self.assertIn("Reply to &lt;legal@example.com&gt; &amp; partners: &lt;b&gt;never&lt;/b&gt;", html)
		self.assertIn("Pay &lt;now&gt; &amp; save", html)
		for twice in ("&amp;lt;", "&amp;gt;", "&amp;amp;"):
			self.assertNotIn(twice, html, "encoded once")
		self.assertIn(disclaimer, result["text"])
		self.assertIn("Pay <now> & save: https://example.com/pay", result["text"])
		again = frappe.get_doc(doc.doctype, doc.name)
		again.save(ignore_permissions=True)
		kept = frappe.db.get_value(doc.doctype, doc.name, ["disclaimer", "cta_label"], as_dict=True)
		self.assertEqual(kept, stored, "saved again: the same words, encoded once")

	def test_whom_the_preview_is_written_for_is_not_a_field_of_the_template(self):
		"""Choosing the person a preview is written for changes nothing in the template: a field of the DocType would
		make the form unsaved at every choice (maintenance#2463), and, kept, would link the template to that person, who
		could then not be deleted. The form draws its own control, outside the document."""
		self.assertIsNone(frappe.get_meta("Email Signature Template").get_field("preview_user"))
		doc = self.saved()
		self.assertNotIn("preview_user", doc.as_dict())

	def test_the_column_left_by_the_old_field_is_dropped(self):
		from frappe_webmail.patches import signature_templates_drop_the_preview_user_column as patch

		table = "tabEmail Signature Template"
		if not frappe.db.has_column("Email Signature Template", "preview_user"):
			frappe.db.sql_ddl(f"alter table `{table}` add column `preview_user` varchar(140)")
		frappe.cache.hdel("table_columns", table)
		patch.execute()
		self.assertFalse(frappe.db.has_column("Email Signature Template", "preview_user"))
		patch.execute()  # run again on a site that no longer has it: nothing happens
		self.assertFalse(frappe.db.has_column("Email Signature Template", "preview_user"))

	def test_an_address_may_be_as_long_as_its_field(self):
		meta = frappe.get_meta("Email Signature Template")
		child = frappe.get_meta("Email Signature Social Link")
		for field in (meta.get_field("cta_url"), child.get_field("url")):
			self.assertEqual(cint(field.length), signatures.MAX_URL, field.fieldname)
		long = "https://example.com/" + "a" * (signatures.MAX_URL - 20)
		self.assertEqual(len(long), signatures.MAX_URL)
		doc = self.saved(cta_label="Go", cta_url=long, social_links=[{"network": "LinkedIn", "url": long}])
		self.assertEqual((doc.cta_url, doc.social_links[0].url), (long, long))
		with self.assertRaises(frappe.ValidationError):
			self.make(cta_label="Go", cta_url=long + "a").insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			self.make(social_links=[{"network": "LinkedIn", "url": long + "a"}]).insert(
				ignore_permissions=True
			)

	def test_only_the_administrators_may_write_it(self):
		meta = frappe.get_meta("Email Signature Template")
		roles = {row.role for row in meta.permissions}
		self.assertIn("System Manager", roles)
		# The System Manager, and the company's administrator (signature_builder.let_the_company_admin_write); never a
		# role that ordinary people, portal users or visitors hold.
		self.assertFalse(roles & BROAD_ROLES, roles)
		self.assertEqual(roles - {"System Manager", "Admin"}, set(), roles)
		rights = {row.role: (row.create, row.write, row.delete) for row in meta.permissions}
		self.assertEqual(rights.get("System Manager"), (1, 1, 1))

	def banner_file(self, extension="png", private=0, content=None):
		"""A picture of the instance's files for a banner, removed after the test: its address. An SVG is one by its
		bytes (Frappe gives a raster picture the extension of its own kind); `content`, bytes of one's own."""
		import io

		from PIL import Image

		buffer = io.BytesIO()
		if content is not None:
			buffer.write(content)
		elif extension == "svg":
			buffer.write(b"<svg xmlns='http://www.w3.org/2000/svg' width='60' height='20'/>")
		else:
			Image.new("RGB", (60, 20), (31, 58, 95)).save(buffer, "GIF" if extension == "gif" else "PNG")
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{PREFIX}-{frappe.generate_hash(length=8)}.{extension}",
				"content": buffer.getvalue(),
				"is_private": private,
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "File", file.name, force=True, ignore_permissions=True)
		return file.file_url

	def test_a_banner_is_a_picture_of_the_instance_with_its_words_and_an_https_link(self):
		picture = self.banner_file()
		doc = self.saved(
			banner_image=f" {picture} ",
			banner_description=" Meet us at the fair ",
			banner_url=" https://example.com/fair ",
		)
		self.assertEqual(
			(doc.banner_image, doc.banner_description, doc.banner_url),
			(picture, "Meet us at the fair", "https://example.com/fair"),
		)
		self.assertEqual(
			self.saved(banner_image=self.banner_file("gif"), banner_description="Fair").banner_url,
			None,
			"a link is optional",
		)
		for values in (
			{"banner_image": picture, "banner_description": ""},
			{"banner_image": picture, "banner_description": "  "},
			{"banner_image": "https://cdn.example.com/banner.png", "banner_description": "Fair"},
			{"banner_image": "/files/../private/files/x.png", "banner_description": "Fair"},
			{"banner_image": self.banner_file("svg"), "banner_description": "Fair"},
			# A template's private file is the System Manager's to read: the others' composers would not show it
			{"banner_image": self.banner_file(private=1), "banner_description": "Fair"},
			# A picture by its name only, and one that is not there
			{"banner_image": self.banner_file(content=b"GIF? no: text"), "banner_description": "Fair"},
			{"banner_image": f"/files/{PREFIX}-gone.png", "banner_description": "Fair"},
			{"banner_image": "/files/%2e%2e/private/files/x.png", "banner_description": "Fair"},
			{"banner_image": picture, "banner_description": "Fair", "banner_url": "http://example.com/fair"},
			{"banner_image": picture, "banner_description": "Fair", "banner_url": "javascript:alert(1)"},
			{"banner_url": "ftp://example.com/fair"},
		):
			with self.assertRaises(frappe.ValidationError, msg=str(values)):
				self.make(**values).insert(ignore_permissions=True)

	def test_the_address_for_everyone_is_an_email_address(self):
		self.assertIsNone(self.saved().contact_email, "none unless it is said")
		self.assertEqual(self.saved(contact_email=" hello@example.com ").contact_email, "hello@example.com")
		self.assertIsNone(self.saved(contact_email="   ").contact_email)
		for bad in ("hello", "hello at example.com", "<b>@x.y</b>", "a@b"):
			with self.assertRaises(frappe.ValidationError, msg=bad):
				self.make(contact_email=bad).insert(ignore_permissions=True)

	def test_the_signature_logo_is_a_public_picture_of_the_instance(self):
		"""Its own logo is shown in every composer and every message, as the banner: a PNG, JPEG or GIF among the public
		files, never a vector file (most mail clients leave one out), never a private one or an address elsewhere."""
		picture = self.banner_file()
		self.assertEqual(self.saved(logo=f" {picture} ").logo, picture)
		self.assertEqual(self.saved(logo=self.banner_file("gif")).logo.endswith(".gif"), True)
		self.assertIsNone(self.saved(logo="  ").logo)
		for bad in (
			self.banner_file("svg"),
			self.banner_file(private=1),
			self.banner_file(content=b"GIF? no: text"),
			f"/files/{PREFIX}-gone.png",
			"https://cdn.example.com/logo.png",
			"/files/../private/files/x.png",
			"/files/%2e%2e/private/files/x.png",
		):
			with self.assertRaises(frappe.ValidationError, msg=bad):
				self.make(logo=bad).insert(ignore_permissions=True)

	def test_the_banner_s_words_are_shown_as_they_were_written(self):
		picture = self.banner_file()
		words = "Fair <b>2027</b> & more"
		doc = self.saved(
			banner_image=picture, banner_description=words, banner_url="https://example.com/fair"
		)
		self.assertFalse(
			frappe.get_meta("Email Signature Template").get_field("banner_description").ignore_xss_filter
		)
		nobody = frappe._dict(
			name="", job_title="", department="", phone="", mobile="", email="", company_name=""
		)
		result = signatures.render_person(frappe.get_doc("Email Signature Template", doc.name), nobody)
		self.assertIn('alt="Fair &lt;b&gt;2027&lt;/b&gt; &amp; more"', result["html"])
		self.assertNotIn("&amp;lt;", result["html"], "encoded once")
		self.assertEqual(result["text"], f"{words}: https://example.com/fair")
