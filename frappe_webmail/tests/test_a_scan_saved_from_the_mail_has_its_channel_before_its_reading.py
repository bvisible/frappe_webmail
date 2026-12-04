# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""A scan saved from the mail has its channel before its reading starts (neoffice-maintenance#3768, part of test 40).

`scans.create` (« Create a scanned document » of the old webmail and of NeoMail) gives neoffice_theme's
`create_document_scan_from_json` the channel « Upload » with the scan itself. It wrote it afterwards, once the reading
was queued: the reading of a PDF that holds several documents splits it only for the channels it accepts, and must
never find a scan without its channel. With the split's key off the scan is born as before: same channel, same
`content_hash`. The act is played by an accountant; the queue is a stand-in that reads the scan at the moment its
reading is queued. Without neoffice_theme's scans, there is nothing to test.

Run with:
    bench --site prodclone.local run-tests --app frappe_webmail \\
        --module frappe_webmail.tests.test_a_scan_saved_from_the_mail_has_its_channel_before_its_reading
"""

import hashlib
import unittest
import uuid
from io import BytesIO
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from pypdf import PdfWriter

from frappe_webmail import scans

SCAN = "Document Scan"
KEY = "nora_scan_bundle"  # the split's key (neoffice_theme)
PREFIX = "_TestMailScanChannel_"


def invented_pdf() -> bytes:
	"""A real PDF of one blank page, with bytes of its own each time: a scan is made once per content."""
	writer = PdfWriter()
	writer.add_blank_page(width=200, height=200)
	writer.add_metadata({"/Title": f"{PREFIX}{uuid.uuid4().hex}"})
	buffer = BytesIO()
	writer.write(buffer)
	return buffer.getvalue()


class TestAScanSavedFromTheMailHasItsChannelBeforeItsReading(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not scans.available():
			raise unittest.SkipTest("scanned documents (neoffice_theme) are not installed on this site")

	def setUp(self):
		frappe.set_user("Administrator")
		self.made = set()
		self.when_queued = {}
		queued = patch("frappe.enqueue", side_effect=self.queued)
		queued.start()
		self.addCleanup(queued.stop)
		self.addCleanup(self.remove)

	def queued(self, method, *args, **kwargs):
		"""What the reading would find: the scan's channel, read at the moment its reading is queued."""
		name = kwargs.get("doc_name")
		if "process_ocr" in str(method) and name:
			self.when_queued[name] = frappe.db.get_value(SCAN, name, "intake_channel")

	def remove(self):
		frappe.set_user("Administrator")
		for name in self.made | set(self.when_queued):
			for file in frappe.get_all(
				"File", {"attached_to_doctype": SCAN, "attached_to_name": name}, pluck="name"
			):
				frappe.delete_doc("File", file, force=True, ignore_permissions=True)
			frappe.db.delete(SCAN, {"name": name})
		for file in frappe.get_all("File", {"file_name": ["like", f"{PREFIX}%"]}, pluck="name"):
			frappe.delete_doc("File", file, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep — the theme commits the scan it creates

	def test_the_channel_is_there_before_the_reading_is_queued(self):
		for key in (0, 1):
			with self.subTest(key=key):
				payload = invented_pdf()
				with patch.dict(frappe.conf, {KEY: key}), as_role("accountant"):
					made = scans.create(payload, f"{PREFIX}{key}.pdf")
				self.made.add(made["name"])
				self.assertFalse(made["duplicate"])
				self.assertEqual(self.when_queued.get(made["name"]), "Upload")
				row = frappe.db.get_value(
					SCAN, made["name"], ["intake_channel", "content_hash"], as_dict=True
				)
				self.assertEqual(
					(row.intake_channel, row.content_hash), ("Upload", hashlib.sha256(payload).hexdigest())
				)
