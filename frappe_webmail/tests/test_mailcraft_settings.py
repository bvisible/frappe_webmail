# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""What NeoMail keeps of a person's window between two visits (mailcraft_settings, maintenance#1956): their rules and
categories, the signatures they made, and the Safe Senders and Blocked Senders of each of their mailboxes, what was marked
done in it and which signature it starts with (maintenance#3596).

Every mailbox offers it; the person reads and writes their own, in a mailbox they may open: a mailbox shared with them
holds their own lists, not its owner's, and a mailbox of somebody else is refused. What is not a rule, a category, a
list of addresses, a list of messages marked done or a list of signatures is refused, and so is too much of it. A site
whose records have no field for what was marked done, or for the signatures, yet (its `bench migrate` to come) neither
says it nor takes it. A person or a mailbox deleted takes its records with it.

Run with:
    bench --site prodclone.local run-tests --app frappe_webmail --module frappe_webmail.tests.test_mailcraft_settings
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from frappe_webmail import mailcraft_jmap as jmap
from frappe_webmail import mailcraft_settings as settings
from frappe_webmail.tests.test_mailcraft_contacts import _mailbox, _user

OWNER = "mailcraft_settings_owner@example.com"  # of the desk, owns OWNER_BOX and SECOND_BOX, shares OWNER_BOX
COLLEAGUE = "mailcraft_settings_colleague@example.com"  # of the desk, OWNER_BOX is shared with them
STRANGER = "mailcraft_settings_stranger@example.com"  # of the desk, nothing shared
OWNER_BOX = "mailcraft_settings_owner@webmail.test"
SECOND_BOX = "mailcraft_settings_second@webmail.test"
STRANGER_BOX = "mailcraft_settings_stranger@webmail.test"
GONE_BOX = "mailcraft_settings_gone@webmail.test"
USERS = (OWNER, COLLEAGUE, STRANGER)

RULE = {
	"name": "Invoices",
	"enabled": True,
	"conditions": [{"type": "subjectContains", "value": "invoice"}],
	"actions": [{"type": "moveTo", "value": {"mailbox": OWNER_BOX, "folder": "MSW52b2ljZXM"}}],
	"stop": False,
}
CATEGORY = {"name": "Customers", "color": [46, 139, 87]}
DONE = {
	"messageId": "plans.42@example.com",
	"from": "MSU5CT1g",
	"at": 1_792_000_000,
	"who": "Grace",
	"subject": "The plans",
}
SIGNATURE = {
	"name": "Work",
	"text": "Ada\nEngines",
	"html": '<p style="color:#1f2937">Ada <a href="https://example.com">Engines</a></p>',
	"pictures": [
		{"id": 1, "name": "logo.png", "mime": "image/png", "data": "iVBORw0KGgo=", "alt": "Engines"}
	],
}


def make_the_fields():
	"""The fields of the records, on a trial copy that was not migrated since the last one was added (`--before`)."""
	frappe.reload_doc("frappe_webmail", "doctype", "neomail_setting", force=True)


class TestMailCraftSettings(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		for user in USERS:
			_user(user, ["Sales User"])
		_mailbox(OWNER_BOX, OWNER, shared_with=(COLLEAGUE,))
		_mailbox(SECOND_BOX, OWNER)
		_mailbox(STRANGER_BOX, STRANGER)
		frappe.db.commit()  # nosemgrep: the users and mailboxes the requests below read

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.db.delete(settings.DOCTYPE, {"user": ["in", USERS]})
		frappe.db.commit()  # nosemgrep: what the methods committed goes too
		super().tearDownClass()

	def setUp(self):
		self.trial = patch.dict(frappe.local.conf, {"neomail_disabled": 0})
		self.trial.start()
		frappe.set_user("Administrator")
		frappe.db.delete(settings.DOCTYPE, {"user": ["in", USERS]})
		frappe.db.commit()  # nosemgrep: each test starts from nothing kept

	def tearDown(self):
		self.trial.stop()
		frappe.local.flags.mailcraft_jmap_user = None
		frappe.set_user("Administrator")

	def _as(self, user):
		frappe.set_user(user)
		frappe.local.flags.mailcraft_jmap_user = user

	def _calls(self, *calls):
		body = json.dumps(
			{
				"using": [jmap.CORE, settings.SETTINGS],
				"methodCalls": [[name, args, f"c{n}"] for n, (name, args) in enumerate(calls)],
			}
		).encode()
		request = SimpleNamespace(
			get_data=lambda: body,
			headers={},
			host="webmail.test",
			method="POST",
			path="/api/method/" + jmap.METHOD_PREFIX + "api",
		)
		with patch.object(frappe.local, "request", request, create=True):
			answer = jmap.api()
		self.assertEqual(answer.status_code, 200, answer.get_data())
		return json.loads(answer.get_data())["methodResponses"]

	def _get(self, box):
		answer = self._calls(("NeomailSettings/get", {"accountId": jmap.account_id(box)}))[0]
		self.assertEqual(answer[0], "NeomailSettings/get", answer)
		return answer[1]

	def _set(self, box, **patch_):
		args = {"accountId": jmap.account_id(box), "update": {settings.SINGLETON: patch_}}
		answer = self._calls(("NeomailSettings/set", args))[0]
		self.assertEqual(answer[0], "NeomailSettings/set", answer)
		return answer[1]

	def test_every_mailbox_offers_it(self):
		self._as(OWNER)
		for box in (OWNER_BOX, SECOND_BOX):
			session = json.loads(jmap.session(box).get_data())
			aid = jmap.account_id(box)
			self.assertIn(settings.SETTINGS, session["capabilities"])
			self.assertEqual(session["primaryAccounts"][settings.SETTINGS], aid)
			taken = session["accounts"][aid]["accountCapabilities"][settings.SETTINGS]
			self.assertEqual(taken["maxSenders"], settings.MAX_SENDERS)
			self.assertEqual(taken["maxDone"], settings.MAX_DONE)

	def test_nothing_kept_says_so(self):
		self._as(OWNER)
		got = self._get(OWNER_BOX)
		self.assertEqual(
			got["list"],
			[
				{
					"id": "singleton",
					"rules": None,
					"categories": None,
					"safeSenders": [],
					"blockedSenders": [],
					"done": [],
					"signaturesState": None,
					"signatureChoice": None,
				}
			],
		)

	def test_what_is_written_is_read_at_the_next_visit(self):
		self._as(OWNER)
		before = self._get(OWNER_BOX)["state"]
		done = self._set(
			OWNER_BOX,
			rules=[RULE],
			categories=[CATEGORY],
			safeSenders=["boss@example.com"],
			blockedSenders=["spam.example"],
		)
		self.assertEqual(done["updated"], {"singleton": None}, done)
		self.assertEqual(done["oldState"], before)
		self.assertNotEqual(done["newState"], before)
		got = self._get(OWNER_BOX)["list"][0]
		self.assertEqual(got["rules"], [RULE])
		self.assertEqual(got["categories"], [CATEGORY])
		self.assertEqual(
			(got["safeSenders"], got["blockedSenders"]), (["boss@example.com"], ["spam.example"])
		)
		self.assertEqual(got, self._get(OWNER_BOX)["list"][0], "read twice, the same")

	def test_the_rules_and_categories_are_the_persons_the_lists_each_mailboxs(self):
		self._as(OWNER)
		self._set(OWNER_BOX, rules=[RULE], categories=[CATEGORY], blockedSenders=["spam.example"])
		second = self._get(SECOND_BOX)["list"][0]
		self.assertEqual((second["rules"], second["categories"]), ([RULE], [CATEGORY]), "the whole window's")
		self.assertEqual(second["blockedSenders"], [], "another mailbox has its own lists")
		self._set(SECOND_BOX, blockedSenders=["other.example"])
		self.assertEqual(self._get(OWNER_BOX)["list"][0]["blockedSenders"], ["spam.example"])

	def test_a_shared_mailbox_holds_each_persons_own_lists(self):
		self._as(OWNER)
		self._set(OWNER_BOX, safeSenders=["owner-friend@example.com"], rules=[RULE])
		self._as(COLLEAGUE)
		got = self._get(OWNER_BOX)["list"][0]
		self.assertEqual((got["safeSenders"], got["rules"]), ([], None), "nothing of the owner's")
		self._set(OWNER_BOX, safeSenders=["colleague-friend@example.com"])
		self._as(OWNER)
		self.assertEqual(self._get(OWNER_BOX)["list"][0]["safeSenders"], ["owner-friend@example.com"])

	def test_somebody_elses_mailbox_is_refused(self):
		self._as(STRANGER)
		for name, args in (
			("NeomailSettings/get", {"accountId": jmap.account_id(OWNER_BOX)}),
			(
				"NeomailSettings/set",
				{
					"accountId": jmap.account_id(OWNER_BOX),
					"update": {"singleton": {"blockedSenders": ["x.example"]}},
				},
			),
		):
			answer = self._calls((name, args))[0]
			self.assertEqual((answer[0], answer[1]["type"]), ("error", "forbidden"), answer)
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists(settings.DOCTYPE, {"user": STRANGER}))
		self._as(STRANGER)
		missing = self._calls(("NeomailSettings/get", {"accountId": "Anope"}))[0]
		self.assertEqual(missing[0], "error")

	def test_what_is_not_a_rule_a_category_or_a_list_is_refused(self):
		self._as(OWNER)
		for patch_ in (
			{"rules": "all"},
			{"rules": [{"name": 3}]},
			{"rules": [{"name": "x", "actions": "delete"}]},
			{"rules": [RULE] * (settings.MAX_RULES + 1)},
			{
				"rules": [
					{
						**RULE,
						"name": "x" * 100,
						"conditions": [{"type": "bodyContains", "value": "y" * 9000}] * 60,
					}
				]
			},
			{"categories": [{"name": "", "color": [1, 2, 3]}]},
			{"categories": [{"name": "Red", "color": [1, 2]}]},
			{"categories": [{"name": "Red", "color": [1, 2, 300]}]},
			{"categories": [{"name": "Red", "color": [True, 2, 3]}]},
			{"blockedSenders": ["two words@example.com"]},
			{"blockedSenders": [""]},
			{"blockedSenders": ["x" * 400]},
			{"safeSenders": ["a@example.com"] * (settings.MAX_SENDERS + 1)},
			{"vacation": []},
		):
			done = self._set(OWNER_BOX, **patch_)
			self.assertIsNone(done["updated"], patch_)
			self.assertEqual(done["notUpdated"]["singleton"]["type"], "invalidProperties", patch_)
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists(settings.DOCTYPE, {"user": OWNER}), "nothing was written")

	def test_ids_that_are_not_a_list_of_strings_are_refused(self):
		self._as(OWNER)
		for ids in ("singleton", 3, [3], ["x"] * 51):
			args = {"accountId": jmap.account_id(OWNER_BOX), "ids": ids}
			answer = self._calls(("NeomailSettings/get", args))[0]
			self.assertEqual((answer[0], answer[1]["type"]), ("error", "invalidArguments"), ids)
		got = self._calls(
			("NeomailSettings/get", {"accountId": jmap.account_id(OWNER_BOX), "ids": ["other"]})
		)[0][1]
		self.assertEqual((got["list"], got["notFound"]), ([], ["other"]))

	def test_one_record_per_person_and_mailbox(self):
		self._as(OWNER)
		self._set(OWNER_BOX, categories=[CATEGORY], blockedSenders=["a.example"])
		self._set(OWNER_BOX, categories=[], blockedSenders=["b.example"])
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count(settings.DOCTYPE, {"user": OWNER, "account": settings.PERSON}), 1)
		self.assertEqual(frappe.db.count(settings.DOCTYPE, {"user": OWNER, "account": OWNER_BOX}), 1)
		with self.assertRaises(frappe.UniqueValidationError):
			frappe.get_doc({"doctype": settings.DOCTYPE, "user": OWNER, "account": OWNER_BOX}).insert(
				ignore_permissions=True
			)
		frappe.db.rollback()

	def test_the_one_object_is_neither_made_nor_destroyed(self):
		self._as(OWNER)
		args = {
			"accountId": jmap.account_id(OWNER_BOX),
			"create": {"k": {"rules": []}},
			"destroy": ["singleton"],
			"update": {"other": {"rules": []}},
		}
		answer = self._calls(("NeomailSettings/set", args))[0][1]
		self.assertEqual(answer["notCreated"], {"k": {"type": "forbidden"}})
		self.assertEqual(answer["notDestroyed"], {"singleton": {"type": "forbidden"}})
		self.assertEqual(answer["notUpdated"], {"other": {"type": "notFound"}})

	def test_a_change_from_an_older_state_is_refused_when_asked(self):
		self._as(OWNER)
		old = self._get(OWNER_BOX)["state"]
		self._set(OWNER_BOX, categories=[CATEGORY])
		args = {
			"accountId": jmap.account_id(OWNER_BOX),
			"ifInState": old,
			"update": {"singleton": {"categories": []}},
		}
		answer = self._calls(("NeomailSettings/set", args))[0]
		self.assertEqual((answer[0], answer[1]["type"]), ("error", "stateMismatch"))
		self.assertEqual(self._get(OWNER_BOX)["list"][0]["categories"], [CATEGORY])

	def test_a_mailbox_or_a_person_deleted_takes_its_records(self):
		frappe.set_user("Administrator")
		_mailbox(GONE_BOX, STRANGER)
		self._as(STRANGER)
		self._set(GONE_BOX, blockedSenders=["x.example"], categories=[CATEGORY])
		frappe.set_user("Administrator")
		self.assertTrue(frappe.db.exists(settings.DOCTYPE, {"user": STRANGER, "account": GONE_BOX}))
		frappe.delete_doc("Webmail Account", GONE_BOX, ignore_permissions=True, force=True)
		self.assertFalse(frappe.db.exists(settings.DOCTYPE, {"account": GONE_BOX}))
		self.assertTrue(frappe.db.exists(settings.DOCTYPE, {"user": STRANGER}), "the person's own stays")
		settings.on_user_trash(SimpleNamespace(name=STRANGER))
		self.assertFalse(frappe.db.exists(settings.DOCTYPE, {"user": STRANGER}))

	def test_only_a_system_manager_reads_the_records_in_the_desk(self):
		self._as(OWNER)
		self._set(OWNER_BOX, categories=[CATEGORY])
		frappe.set_user(OWNER)
		self.assertFalse(frappe.has_permission(settings.DOCTYPE, "read"))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_list(settings.DOCTYPE)

	def test_what_was_marked_done_is_each_mailboxs_and_each_persons(self):
		self._as(OWNER)
		later = {**DONE, "messageId": "offer.7@example.com", "at": DONE["at"] + 60}
		done = self._set(OWNER_BOX, done=[later, DONE], blockedSenders=["spam.example"])
		self.assertEqual(done["updated"], {"singleton": None}, done)
		got = self._get(OWNER_BOX)["list"][0]
		self.assertEqual((got["done"], got["blockedSenders"]), ([later, DONE], ["spam.example"]))
		self.assertEqual(self._get(SECOND_BOX)["list"][0]["done"], [], "another mailbox has its own")
		# Changed: what it holds changes, and the state with it.
		before = self._get(OWNER_BOX)["state"]
		self._set(OWNER_BOX, done=[DONE])
		self.assertEqual(self._get(OWNER_BOX)["list"][0]["done"], [DONE])
		self.assertNotEqual(self._get(OWNER_BOX)["state"], before)
		# A mailbox shared with a colleague: their own, not the owner's.
		self._as(COLLEAGUE)
		self.assertEqual(self._get(OWNER_BOX)["list"][0]["done"], [])
		self._set(OWNER_BOX, done=[later])
		self._as(OWNER)
		self.assertEqual(self._get(OWNER_BOX)["list"][0]["done"], [DONE])

	def test_what_is_not_a_list_of_messages_marked_done_is_refused(self):
		self._as(OWNER)
		for done in (
			"all",
			[DONE] * (settings.MAX_DONE + 1),
			["plans.42@example.com"],
			[{**DONE, "messageId": ""}],
			[{**DONE, "messageId": 42}],
			[{**DONE, "messageId": "x" * 1_001}],
			[{key: value for key, value in DONE.items() if key != "at"}],
			[{**DONE, "at": "today"}],
			[{**DONE, "at": True}],
			[{**DONE, "at": -1}],
			[{**DONE, "who": 3}],
			[{**DONE, "subject": "s" * 1_001}],
			# (Each entry within its bounds, but too much of them: past MAX_DONE_BYTES.)
			[
				{
					**DONE,
					"messageId": f"m{n}@example.com",
					"from": "f" * 1_000,
					"subject": "s" * 1_000,
					"who": "w" * 1_000,
				}
				for n in range(200)
			],
		):
			answer = self._set(OWNER_BOX, done=done)
			self.assertIsNone(answer["updated"], str(done)[:80])
			self.assertEqual(answer["notUpdated"]["singleton"]["type"], "invalidProperties", str(done)[:80])
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists(settings.DOCTYPE, {"user": OWNER}), "nothing was written")

	def test_each_message_marked_done_is_kept_once_and_in_its_shape(self):
		self._as(OWNER)
		other = {**DONE, "messageId": "offer.7@example.com"}
		# Whatever else an entry carries is not kept (a number JSON can't hold would fail in the database), and a message
		# named twice is kept as it is named first.
		loose = {**DONE, "extra": {"deep": [1]}, "score": float("nan")}
		bare = {"messageId": "bare.1@example.com", "at": DONE["at"]}
		answer = self._set(OWNER_BOX, done=[loose, {**DONE, "at": DONE["at"] - 60}, other, bare])
		self.assertEqual(answer["updated"], {"singleton": None}, answer)
		got = self._get(OWNER_BOX)
		whole_bare = {**bare, "from": "", "who": "", "subject": ""}
		self.assertEqual(got["list"][0]["done"], [DONE, other, whole_bare])
		self.assertEqual(self._get(OWNER_BOX)["state"], got["state"], "read twice, the same state")
		# As many as NeoMail keeps go through.
		most = [{**DONE, "messageId": f"m{n}@example.com"} for n in range(settings.MAX_DONE)]
		self.assertEqual(self._set(OWNER_BOX, done=most)["updated"], {"singleton": None})
		self.assertEqual(len(self._get(OWNER_BOX)["list"][0]["done"]), settings.MAX_DONE)

	def test_a_site_still_to_migrate_neither_says_nor_takes_what_was_marked_done(self):
		self._as(OWNER)
		with patch.object(settings, "_keeps_done", return_value=False):
			session = json.loads(jmap.session(OWNER_BOX).get_data())
			taken = session["accounts"][jmap.account_id(OWNER_BOX)]["accountCapabilities"][settings.SETTINGS]
			self.assertNotIn("maxDone", taken, "its session doesn't offer what it refuses")
			self.assertEqual(taken["maxSenders"], settings.MAX_SENDERS)
			got = self._get(OWNER_BOX)["list"][0]
			self.assertNotIn("done", got, "NeoMail then never sends it")
			answer = self._set(OWNER_BOX, done=[DONE])
			self.assertEqual(answer["notUpdated"]["singleton"]["type"], "invalidProperties")
			self.assertEqual(
				self._set(OWNER_BOX, blockedSenders=["spam.example"])["updated"], {"singleton": None}
			)
			self.assertEqual(self._get(OWNER_BOX)["list"][0]["blockedSenders"], ["spam.example"])
		self.assertEqual(self._get(OWNER_BOX)["list"][0]["done"], [])

	def test_a_site_without_the_table_yet_doesnt_fail_on_what_was_marked_done(self):
		with patch.object(frappe.db, "table_exists", return_value=False):
			self.assertFalse(settings._keeps_done())

	def _signatures(self, box):
		"""The person's signatures, asked for by name: the answer without `properties` only says at which state they are."""
		args = {"accountId": jmap.account_id(box), "ids": ["singleton"], "properties": ["signatures"]}
		answer = self._calls(("NeomailSettings/get", args))[0]
		self.assertEqual(answer[0], "NeomailSettings/get", answer)
		return answer[1]["list"][0]

	def test_a_signature_made_in_one_window_is_read_in_the_next(self):
		self._as(OWNER)
		self.assertEqual(self._signatures(OWNER_BOX), {"id": "singleton", "signatures": None}, "never kept")
		before = self._get(OWNER_BOX)
		choice = {"new": "Work", "reply": ""}
		done = self._set(OWNER_BOX, signatures=[SIGNATURE], signatureChoice=choice)
		self.assertEqual(done["updated"], {"singleton": None}, done)
		self.assertNotEqual(done["newState"], before["state"])
		# As it was made, its HTML and its pictures with it, at the first write and at the next ones.
		self.assertEqual(self._signatures(OWNER_BOX)["signatures"], [SIGNATURE])
		self._set(OWNER_BOX, signatures=[SIGNATURE])
		self.assertEqual(self._signatures(OWNER_BOX)["signatures"], [SIGNATURE])
		got = self._get(OWNER_BOX)["list"][0]
		self.assertEqual(got["signatureChoice"], choice)
		self.assertTrue(got["signaturesState"])
		# Taken away, all of them: an empty list, which is not « never kept ».
		self._set(OWNER_BOX, signatures=[], signatureChoice=None)
		self.assertEqual(self._signatures(OWNER_BOX)["signatures"], [])
		after = self._get(OWNER_BOX)["list"][0]
		self.assertIsNone(after["signatureChoice"])
		self.assertNotIn(after["signaturesState"], (None, got["signaturesState"]))

	def test_the_answer_every_window_reads_again_and_again_doesnt_carry_the_signatures(self):
		self._as(OWNER)
		self._set(OWNER_BOX, signatures=[SIGNATURE])
		got = self._get(OWNER_BOX)
		self.assertNotIn("signatures", got["list"][0], "their pictures weigh: only the state they are at")
		# The same signatures are at the same state in each mailbox; others are at another one, and so is the object.
		self.assertEqual(
			self._get(SECOND_BOX)["list"][0]["signaturesState"], got["list"][0]["signaturesState"]
		)
		self._set(SECOND_BOX, signatures=[{**SIGNATURE, "text": "Ada"}])
		later = self._get(OWNER_BOX)
		self.assertNotEqual(later["list"][0]["signaturesState"], got["list"][0]["signaturesState"])
		self.assertNotEqual(later["state"], got["state"], "a write from an older state is refused")

	def test_the_properties_asked_for_are_the_ones_answered(self):
		self._as(OWNER)
		self._set(OWNER_BOX, signatures=[SIGNATURE], categories=[CATEGORY])
		args = {"accountId": jmap.account_id(OWNER_BOX), "properties": ["categories", "signaturesState"]}
		got = self._calls(("NeomailSettings/get", args))[0][1]["list"][0]
		self.assertEqual(set(got), {"id", "categories", "signaturesState"})
		for properties in ("signatures", [3], ["signature"], ["x"] * 51):
			args = {"accountId": jmap.account_id(OWNER_BOX), "properties": properties}
			answer = self._calls(("NeomailSettings/get", args))[0]
			self.assertEqual((answer[0], answer[1]["type"]), ("error", "invalidArguments"), properties)

	def test_the_signatures_are_the_persons_and_which_one_a_mailbox_starts_with_is_its_own(self):
		self._as(OWNER)
		self._set(OWNER_BOX, signatures=[SIGNATURE], signatureChoice={"new": "Work", "reply": "Work"})
		self.assertEqual(self._signatures(SECOND_BOX)["signatures"], [SIGNATURE], "the whole window's")
		self.assertIsNone(self._get(SECOND_BOX)["list"][0]["signatureChoice"], "another mailbox has its own")

	def test_nobody_reads_or_writes_another_persons_signatures(self):
		self._as(OWNER)
		self._set(OWNER_BOX, signatures=[SIGNATURE], signatureChoice={"new": "Work", "reply": "Work"})
		# A colleague the mailbox is shared with: their own, not the owner's.
		self._as(COLLEAGUE)
		self.assertIsNone(self._signatures(OWNER_BOX)["signatures"])
		got = self._get(OWNER_BOX)["list"][0]
		self.assertEqual((got["signaturesState"], got["signatureChoice"]), (None, None))
		self._set(OWNER_BOX, signatures=[{"name": "Theirs", "text": "Grace"}])
		self._as(OWNER)
		self.assertEqual(self._signatures(OWNER_BOX)["signatures"], [SIGNATURE])
		# Somebody else, in the owner's mailbox: refused, reading and writing.
		self._as(STRANGER)
		aid = jmap.account_id(OWNER_BOX)
		for name, args in (
			("NeomailSettings/get", {"accountId": aid, "properties": ["signatures"]}),
			("NeomailSettings/set", {"accountId": aid, "update": {"singleton": {"signatures": []}}}),
		):
			answer = self._calls((name, args))[0]
			self.assertEqual((answer[0], answer[1]["type"]), ("error", "forbidden"), answer)
		self._as(OWNER)
		self.assertEqual(self._signatures(OWNER_BOX)["signatures"], [SIGNATURE])
		# Nor through the desk: an ordinary person has no right on the records, not even on their own.
		frappe.set_user(COLLEAGUE)
		with self.assertRaises(frappe.PermissionError):
			frappe.get_list(settings.DOCTYPE, fields=["signatures"])

	def test_what_is_not_a_list_of_signatures_or_a_choice_is_refused(self):
		self._as(OWNER)
		heavy = {**SIGNATURE, "html": "é" * 100_000}
		for patch_ in (
			{"signatures": "all"},
			{"signatures": ["Work"]},
			{"signatures": [{"text": "no name"}]},
			{"signatures": [{"name": " "}]},
			{"signatures": [{"name": 3}]},
			{"signatures": [{"name": "x" * 256}]},
			{"signatures": [SIGNATURE, {"name": "WORK"}]},  # two of a name: MailCraft finds one by it
			{"signatures": [{"name": "Work", "score": float("nan")}]},  # no JSON the browser reads
			{"signatures": [{"name": f"s{n}"} for n in range(settings.MAX_SIGNATURES + 1)]},
			{"signatures": [{**heavy, "name": f"s{n}"} for n in range(50)]},
			{"signatureChoice": "Work"},
			{"signatureChoice": {"new": "Work"}},
			{"signatureChoice": {"new": "Work", "reply": 3}},
			{"signatureChoice": {"new": "Work", "reply": "x" * 256}},
			{"signatureChoice": {"new": "Work", "reply": "", "other": ""}},
		):
			done = self._set(OWNER_BOX, **patch_)
			self.assertIsNone(done["updated"], str(patch_)[:80])
			self.assertEqual(done["notUpdated"]["singleton"]["type"], "invalidProperties", str(patch_)[:80])
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists(settings.DOCTYPE, {"user": OWNER}), "nothing was written")

	def test_two_names_mailcraft_tells_apart_are_two_signatures(self):
		self._as(OWNER)
		both = [{"name": "Équipe", "text": "Marc"}, {"name": "équipe", "text": "Marc Favre"}]
		self.assertEqual(self._set(OWNER_BOX, signatures=both)["updated"], {"singleton": None})
		self.assertEqual(self._signatures(OWNER_BOX)["signatures"], both)

	def test_every_mailbox_says_how_many_signatures_it_takes(self):
		self._as(OWNER)
		session = json.loads(jmap.session(OWNER_BOX).get_data())
		taken = session["accounts"][jmap.account_id(OWNER_BOX)]["accountCapabilities"][settings.SETTINGS]
		self.assertEqual(taken["maxSignatures"], settings.MAX_SIGNATURES)
		self.assertEqual(taken["maxSignaturesBytes"], settings.MAX_SIGNATURES_BYTES)
		most = session["capabilities"][jmap.CORE]["maxSizeRequest"]
		self.assertLess(settings.MAX_SIGNATURES_BYTES, most / 2, "a request may carry them all")

	def test_a_site_still_to_migrate_neither_says_nor_takes_the_signatures(self):
		self._as(OWNER)
		with patch.object(settings, "_keeps_signatures", return_value=False):
			session = json.loads(jmap.session(OWNER_BOX).get_data())
			taken = session["accounts"][jmap.account_id(OWNER_BOX)]["accountCapabilities"][settings.SETTINGS]
			self.assertNotIn("maxSignatures", taken, "its session doesn't offer what it refuses")
			self.assertEqual(taken["maxDone"], settings.MAX_DONE)
			got = self._get(OWNER_BOX)["list"][0]
			self.assertNotIn("signaturesState", got, "NeoMail then never sends them")
			self.assertNotIn("signatureChoice", got)
			for patch_ in ({"signatures": [SIGNATURE]}, {"signatureChoice": {"new": "", "reply": ""}}):
				answer = self._set(OWNER_BOX, **patch_)
				self.assertEqual(answer["notUpdated"]["singleton"]["type"], "invalidProperties", patch_)
			self.assertEqual(self._set(OWNER_BOX, categories=[CATEGORY])["updated"], {"singleton": None})
			self.assertEqual(self._get(OWNER_BOX)["list"][0]["categories"], [CATEGORY])
		self.assertIsNone(self._signatures(OWNER_BOX)["signatures"])

	def test_a_person_deleted_takes_their_signatures(self):
		self._as(OWNER)
		self._set(OWNER_BOX, signatures=[SIGNATURE], signatureChoice={"new": "Work", "reply": ""})
		frappe.set_user("Administrator")
		settings.on_user_trash(SimpleNamespace(name=OWNER))
		self.assertFalse(frappe.db.exists(settings.DOCTYPE, {"user": OWNER}))
