# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""The webmail's one door into the Drive of suite (0.1.0, `frappe_webmail.drive`).

Two kinds of tests. Those that need no suite (the cleaning of a name, the contract's way of reading a signature, what
`available` says when suite is not there or is not the Drive of 0.1.0) run everywhere, in the app's own CI included.
Those that act on the Drive itself run on a site that has suite, with the person's own rights, and are skipped
elsewhere; the app's CI installs no suite. The door commits nothing, so each test's writes are rolled back.
"""

import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe

from frappe_webmail import drive
from frappe_webmail.tests.test_api import TestWebmailAPIBase

PDF = b"%PDF-1.4\n%door test\n"


class TestWhereThereIsNoDrive(unittest.TestCase):
	def test_without_suite_nothing_is_offered(self):
		with patch.object(frappe, "get_installed_apps", return_value=["frappe"]):
			self.assertFalse(drive.available())

	def test_a_suite_without_the_interface_of_0_1_0_is_not_the_drive(self):
		# suite is installed, its `drive` has none of the calls this door makes (an older suite)
		older = SimpleNamespace(create_folder=lambda *args: None)
		with (
			patch.object(frappe, "get_installed_apps", return_value=["frappe", "suite"]),
			patch.dict(sys.modules, {"suite": SimpleNamespace(drive=older)}),
		):
			self.assertFalse(drive.available())

	def test_every_call_that_needs_the_drive_refuses_without_it(self):
		with patch.object(drive, "available", return_value=False):
			for call in (
				drive.roots,
				lambda: drive.children("x"),
				lambda: drive.create_folder("x", "y"),
				lambda: drive.deposit(b"x", "y", "z"),
				lambda: drive.read("x"),
				drive.home,
			):
				with self.assertRaises(frappe.ValidationError):
					call()

	def test_what_is_not_a_node_name_is_no_folder_and_asks_nothing_of_the_drive(self):
		with (
			patch.object(drive, "available", return_value=True),
			patch.object(drive, "_core", side_effect=AssertionError("the Drive was asked")),
		):
			for wrong in (None, "", {"name": "x"}, ["x"], 7, "a" * 500):
				self.assertIsNone(drive.describe(wrong))
				self.assertFalse(drive.can_read(wrong))
				self.assertFalse(drive.can_upload(wrong))
				self.assertIsNone(drive.folder_entry(wrong))
				self.assertIsNone(drive.usable_file(wrong))
				with self.assertRaises(frappe.DoesNotExistError):
					drive.read(wrong)


class TestTheNameOfAFile(unittest.TestCase):
	def test_what_would_cut_a_path_is_left_out(self):
		self.assertEqual(drive.safe_name("a/b\\c.pdf"), "a-b-c.pdf")
		self.assertEqual(drive.safe_name("line\r\nbreak\t.txt"), "line  break .txt")
		self.assertEqual(drive.safe_name("nul\x00l.pdf"), "null.pdf")

	def test_a_name_with_nothing_left_gets_one(self):
		for empty in (None, "", "  ", "...", " . "):
			self.assertEqual(drive.safe_name(empty), "attachment")

	def test_a_long_name_keeps_its_extension_and_room_for_a_number(self):
		long = drive.safe_name("a" * 300 + ".pdf")
		self.assertTrue(long.endswith("a.pdf"))
		# The Drive's titles hold 140 characters, and a taken title is numbered (« Facture (2).pdf »)
		self.assertLessEqual(len(long), drive.MAX_NAME)
		self.assertLessEqual(len(long) + len(" (99)"), 140)


class TestWhatTheContractReads(unittest.TestCase):
	"""`contract_problems` reads signatures: it must see a change, and let a compatible one through."""

	def setUp(self):
		self.module = types.ModuleType("webmail_contract_probe")

		def stored(node):
			return node

		def children(principals, parent, *, cursor=None, limit=50):
			return None

		def views(principals, name, **filters):
			return None

		self.module.stored, self.module.children, self.module.views = stored, children, views
		sys.modules[self.module.__name__] = self.module

	def tearDown(self):
		sys.modules.pop(self.module.__name__, None)

	def problem(self, name, positional, keywords=()):
		return drive._signature_problem(f"webmail_contract_probe.{name}", positional, keywords)

	def test_a_signature_that_still_fits_is_no_problem(self):
		self.assertIsNone(self.problem("stored", ("node",)))
		self.assertIsNone(self.problem("children", ("principals", "parent"), ("cursor", "limit")))
		# A function that takes any keyword takes this one too
		self.assertIsNone(self.problem("views", ("principals", "name"), ("term", "listing_types")))

	def test_a_renamed_or_reordered_parameter_is_seen(self):
		self.assertIn("first parameters", self.problem("stored", ("principals",)))
		self.assertIn("first parameters", self.problem("children", ("parent", "principals")))

	def test_a_keyword_the_function_lost_is_seen(self):
		self.assertIn("no parameter", self.problem("children", ("principals", "parent"), ("listing_types",)))

	def test_a_function_that_is_gone_is_seen(self):
		self.assertIn("not found", self.problem("vanished", ("node",)))
		self.assertIn("not found", drive._signature_problem("webmail_no_such_module.stored", ("node",), ()))


def trash(node):
	"""Put `node` in the Drive's bin as the session's person does (the part of the Drive this door does not use)."""
	drive._core("nodes").update(drive._principals(), node, state="Trashed")


class DoorCase(TestWebmailAPIBase):
	"""The test user's own Drive and a folder of it, made by the Drive's own call; the writes are rolled back."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not drive.available():
			raise unittest.SkipTest("the Drive (suite 0.1.0) is not installed on this site")

	def setUp(self):
		super().setUp()
		self.home = drive.home()
		self.folder = drive.ensure_folder(self.home, f"Door test {frappe.generate_hash(length=6)}")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		super().tearDown()

	def another_person_s_folder(self):
		"""A folder in the Drive of somebody else, who shares nothing with the test user."""
		other = "webmail_other@example.com"
		if not frappe.db.exists("User", other):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": other,
					"first_name": "Webmail",
					"last_name": "Other",
					"send_welcome_email": 0,
					"user_type": "System User",
				}
			).insert(ignore_permissions=True)
		frappe.set_user(other)
		private = drive.ensure_folder(drive.home(), f"Private {frappe.generate_hash(length=6)}")
		frappe.set_user(self.test_user)
		return private


class TestTheContract(DoorCase):
	def test_suite_still_offers_what_the_door_calls(self):
		"""Red when a merge of the upstream renames a function or a parameter, or drops a column the door reads."""
		self.assertEqual(drive.contract_problems(), [])


class TestTheFolders(DoorCase):
	def test_a_folder_of_the_person_is_one_they_may_fill(self):
		entry = drive.folder_entry(self.folder)
		self.assertEqual(
			(entry["name"], entry["kind"], entry["can_write"]),
			(self.folder, "folder", True),
		)
		self.assertEqual(entry["path"], f"My Drive / {drive.describe(self.folder).title}")

	def test_the_own_drive_is_the_first_root(self):
		first = drive.roots()[0]
		self.assertEqual((first["name"], first["kind"], first["title"]), (self.home, "home", "My Drive"))
		self.assertTrue(first["can_write"])
		# And its path is its name
		self.assertEqual(drive.folder_entry(self.home)["path"], "My Drive")

	def test_a_folder_of_someone_else_is_no_folder_here(self):
		private = self.another_person_s_folder()
		self.assertIsNone(drive.folder_entry(private))
		self.assertFalse(drive.can_upload(private))
		self.assertFalse(drive.can_read(private))
		# The picker says « gone », never that it exists
		with self.assertRaises(frappe.DoesNotExistError):
			drive.children(private)

	def test_a_folder_in_the_bin_is_gone(self):
		trash(self.folder)
		self.assertIsNone(drive.folder_entry(self.folder))
		with self.assertRaises(frappe.DoesNotExistError):
			drive.children(self.folder)
		self.assertNotIn(self.folder, [f["name"] for f in drive.children(self.home)])

	def test_a_file_is_no_folder(self):
		saved = drive.deposit(PDF, "no-folder.pdf", self.folder)
		self.assertIsNone(drive.folder_entry(saved.name))
		with self.assertRaises(frappe.DoesNotExistError):
			drive.deposit(PDF, "x.pdf", saved.name)

	def test_the_children_are_the_folders_with_what_may_be_done_in_them(self):
		inner = drive.create_folder(self.folder, "Inner")
		self.assertEqual(inner["title"], "Inner")
		self.assertTrue(inner["can_write"])
		kids = drive.children(self.folder)
		self.assertEqual([k["name"] for k in kids], [inner["name"]])
		# A folder with a subfolder says so, so the picker draws its arrow
		self.assertTrue(
			next(k for k in drive.children(self.home) if k["name"] == self.folder)["has_children"]
		)
		self.assertFalse(kids[0]["has_children"])

	def test_a_new_folder_of_the_same_name_is_the_same_folder(self):
		first = drive.create_folder(self.folder, "Factures / 2026")
		self.assertEqual(first["title"], "Factures - 2026")
		self.assertEqual(drive.create_folder(self.folder, "Factures / 2026")["name"], first["name"])

	def test_two_who_make_the_same_folder_at_once_find_one_folder(self):
		from suite import drive as suite_drive

		real = suite_drive.ensure_folder
		calls = []

		def raced(parent, title):
			calls.append(1)
			if len(calls) == 1:
				raise suite_drive.DriveConflict("the other one made it first")
			return real(parent, title)

		with patch.object(suite_drive, "ensure_folder", side_effect=raced):
			made = drive.ensure_folder(self.folder, "Race")
		self.assertEqual(len(calls), 2)
		self.assertEqual(drive.describe(made).title, "Race")

	def test_a_conflict_that_does_not_go_away_is_said(self):
		from suite import drive as suite_drive

		with (
			patch.object(suite_drive, "ensure_folder", side_effect=suite_drive.DriveConflict("again")),
			self.assertRaises(suite_drive.DriveConflict),
		):
			drive.ensure_folder(self.folder, "Race")

	def test_a_search_finds_the_folders_the_person_may_fill_with_their_path(self):
		title = drive.describe(self.folder).title
		found = drive.search(title)
		self.assertEqual([(f["name"], f["path"]) for f in found], [(self.folder, f"My Drive / {title}")])
		self.assertEqual(drive.search("   "), [])
		self.assertEqual(drive.search(None), [])

	def test_someone_else_s_folder_is_not_found_by_a_search(self):
		private = self.another_person_s_folder()
		other = frappe.db.get_value("Drive Node", private, "owner")
		frappe.set_user(other)
		title = drive.describe(private).title
		frappe.set_user(self.test_user)
		self.assertEqual(drive.search(title), [])

	def test_an_account_with_no_drive_of_its_own_is_told_so(self):
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.PermissionError):
			drive.home()


class TestTheBytes(DoorCase):
	def test_a_deposit_is_a_file_of_the_folder_in_the_person_s_name(self):
		saved = drive.deposit(PDF, "Relevé.pdf", self.folder)
		node = drive.describe(saved.name)
		self.assertEqual(
			(saved.name, saved.file_name, saved.folder, saved.title),
			(node.name, "Relevé.pdf", self.folder, "Relevé.pdf"),
		)
		self.assertEqual(
			(node.kind, node.owner, node.size, node.mime),
			("file", self.test_user, len(PDF), "application/pdf"),
		)
		self.assertEqual(drive.read(saved.name), ("Relevé.pdf", "application/pdf", PDF))

	def test_the_same_name_is_numbered_by_the_drive_never_overwritten(self):
		first = drive.deposit(PDF, "Same.pdf", self.folder)
		second = drive.deposit(PDF + b"more", "Same.pdf", self.folder)
		self.assertEqual((first.file_name, second.file_name), ("Same.pdf", "Same (2).pdf"))
		self.assertEqual(drive.read(first.name)[2], PDF)
		self.assertEqual(drive.read(second.name)[2], PDF + b"more")

	def test_the_same_bytes_under_two_names_are_two_files(self):
		first = drive.deposit(PDF, "One.pdf", self.folder)
		second = drive.deposit(PDF, "Two.pdf", self.folder)
		self.assertNotEqual(first.name, second.name)
		self.assertEqual((drive.read(first.name)[2], drive.read(second.name)[2]), (PDF, PDF))

	def test_a_name_that_would_cut_a_path_is_cleaned(self):
		path = drive.deposit(PDF, "../../etc/passwd", self.folder).file_name
		self.assertEqual((path.count("/"), path.startswith(".")), (0, False), path)
		long = drive.deposit(PDF, "b" * 400 + ".pdf", self.folder)
		self.assertTrue(long.file_name.endswith("b.pdf"))
		self.assertLessEqual(len(long.file_name), 140)

	def test_a_folder_the_person_may_not_fill_takes_nothing(self):
		private = self.another_person_s_folder()
		with self.assertRaises(frappe.PermissionError):
			drive.deposit(PDF, "x.pdf", private)
		with self.assertRaises(frappe.PermissionError):
			drive.create_folder(private, "x")
		other = frappe.db.get_value("Drive Node", private, "owner")
		frappe.set_user(other)
		self.assertEqual(drive.children(private), [])
		frappe.set_user(self.test_user)

	def test_a_title_taken_while_the_bytes_are_stored_is_asked_again(self):
		from suite import drive as suite_drive

		real = suite_drive.store_file
		calls = []

		def raced(parent, title, stream, **options):
			calls.append(1)
			if len(calls) == 1:
				raise suite_drive.DriveConflict("taken meanwhile")
			return real(parent, title, stream, **options)

		with patch.object(suite_drive, "store_file", side_effect=raced):
			saved = drive.deposit(PDF, "Race.pdf", self.folder)
		self.assertEqual(len(calls), 2)
		self.assertEqual(drive.read(saved.name)[2], PDF)

	def test_a_drive_that_is_full_says_so_and_keeps_nothing(self):
		from suite import drive as suite_drive

		with (
			patch.object(suite_drive, "store_file", side_effect=suite_drive.DriveOverQuota("full")),
			self.assertRaises(suite_drive.DriveOverQuota),
		):
			drive.deposit(PDF, "Big.pdf", self.folder)
		self.assertEqual(frappe.db.count("Drive Node", {"parent_node": self.folder}), 0)

	def test_a_file_in_the_bin_cannot_be_read_here(self):
		saved = drive.deposit(PDF, "Gone.pdf", self.folder)
		trash(saved.name)
		with self.assertRaises(frappe.DoesNotExistError):
			drive.read(saved.name)

	def test_a_file_of_someone_else_cannot_be_read(self):
		private = self.another_person_s_folder()
		other = frappe.db.get_value("Drive Node", private, "owner")
		frappe.set_user(other)
		secret = drive.deposit(PDF, "secret.pdf", private).name
		frappe.set_user(self.test_user)
		self.assertIsNone(drive.usable_file(secret))
		with self.assertRaises(frappe.PermissionError):
			drive.read(secret)

	def test_a_folder_is_no_file_to_read(self):
		with self.assertRaises(frappe.DoesNotExistError):
			drive.read(self.folder)

	def test_the_addresses_are_the_drive_s_own(self):
		saved = drive.deposit(PDF, "Url.pdf", self.folder)
		self.assertEqual(drive.file_url(saved.name), f"/d/{saved.name}")
		self.assertEqual(drive.folder_url(self.folder), f"/drive/f/{self.folder}")


class TestTheListing(DoorCase):
	def test_a_folder_lists_its_subfolders_and_its_files(self):
		inner = drive.create_folder(self.folder, "Inner")
		saved = drive.deposit(PDF, "Listed.pdf", self.folder)
		listed = drive.listing(self.folder)
		self.assertEqual([f["name"] for f in listed["folders"]], [inner["name"]])
		self.assertEqual([f["name"] for f in listed["files"]], [saved.name])
		file = listed["files"][0]
		self.assertEqual(
			(file["title"], file["file_size"], file["mime_type"]), ("Listed.pdf", len(PDF), "application/pdf")
		)

	def test_without_a_folder_it_starts_in_the_own_drive(self):
		self.assertIn(self.folder, [f["name"] for f in drive.listing()["folders"]])

	def test_a_search_goes_across_what_the_person_may_read(self):
		saved = drive.deposit(PDF, "Quarterly report.pdf", self.folder)
		self.assertIn(saved.name, [f["name"] for f in drive.listing(search="Quarterly report")["files"]])
		self.assertEqual(drive.listing(search="no such thing here 4821")["files"], [])

	def test_a_folder_that_is_gone_or_not_theirs_is_gone(self):
		private = self.another_person_s_folder()
		for folder in (private, "no-such-node"):
			with self.assertRaises(frappe.DoesNotExistError):
				drive.listing(folder)

	def test_the_number_of_files_is_bounded(self):
		for index in range(4):
			drive.deposit(PDF + bytes([index]), f"File {index}.pdf", self.folder)
		self.assertEqual(len(drive.listing(self.folder, limit=2)["files"]), 2)


class TestAFileOfTheDriveThePersonMayWrite(DoorCase):
	def test_a_file_of_the_person_is_usable(self):
		saved = drive.deposit(PDF, "Mine.pdf", self.folder)
		usable = drive.usable_file(saved.name)
		self.assertEqual(
			(usable.name, usable.file_name, usable.folder), (saved.name, "Mine.pdf", self.folder)
		)

	def test_a_file_in_the_bin_is_not(self):
		saved = drive.deposit(PDF, "Binned.pdf", self.folder)
		trash(saved.name)
		self.assertIsNone(drive.usable_file(saved.name))

	def test_a_file_under_a_folder_in_the_bin_is_not(self):
		saved = drive.deposit(PDF, "Under.pdf", self.folder)
		trash(self.folder)
		self.assertIsNone(drive.usable_file(saved.name))

	def test_a_folder_is_not_a_file(self):
		self.assertIsNone(drive.usable_file(self.folder))


class TestTheEditors(DoorCase):
	def test_what_the_editors_say_is_read_as_the_drive_gives_it(self):
		self.assertIsInstance(drive.editors(), dict)
		opened = drive.opened_extensions()
		self.assertIsInstance(opened, dict)
		# What an editor writes back is among what it opens
		for extension, editor in {"docx": "word", "xlsx": "sheet", "pptx": "deck", "pdf": "pdf"}.items():
			if editor in drive.editors():
				self.assertEqual(opened.get(extension), editor)

	def test_a_file_that_was_never_imported_has_no_saved_copy(self):
		saved = drive.deposit(PDF, "Never.pdf", self.folder)
		self.assertEqual(drive.saved_from(saved.name), [])
		for wrong in (None, "", {"x": 1}, "no-such-node"):
			self.assertEqual(drive.saved_from(wrong), [])

	def test_a_suite_without_editors_offers_none(self):
		with patch.object(drive, "_core", side_effect=ImportError("no editors here")):
			self.assertEqual(
				(drive.editors(), drive.opened_extensions(), drive.saved_from("x")), ({}, {}, [])
			)
