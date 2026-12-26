# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""
What NeoMail keeps of a person's window between two visits (maintenance#1956): their rules, their categories, the
signatures they made (maintenance#3596), and, for each of their mailboxes, its Safe Senders and Blocked Senders, what they
marked done in it (« Marqués comme traités ») and which signatures it starts with. NeoMail's tab in the desk and the
window of Neodesk keep nothing of their own (the browser build's `keeps_local`): without this, all of it was gone at the
next visit.

Where it is kept. The mailboxes are the person's own at their provider (IMAP, read through the webmail): no standard place
there takes MailCraft's rules or lists (no JMAP for Sieve, RFC 9661, over IMAP; ManageSieve is not offered by every
provider). So the instance keeps them, in `NeoMail Setting`: one record of the person for the rules, the categories and
the signatures, which are their whole window's (`account` PERSON), and one record per mailbox for its two lists, what was
marked done in it and the signatures it starts with, the person's own even in a mailbox shared with them. What they hold
is MailCraft's own shape (a rule's conditions and actions, a category's name and colour), checked for its shape and its
size only; a rule that files into a folder names it by its mailbox and the folder's id on the server, never by an id of
this visit. What was marked done names each message by its Message-ID (an id of the facade names the place, and changes
as the message goes to the Archive) and the folder it came from by its id on the server, with when (seconds) and what its
row said; NeoMail keeps the last week's, MAX_DONE at most, and puts back those whose message is in the mailbox's Archive.

The signatures are those the person made in NeoMail, or changed there: the one a mailbox's page hands over (the company's,
webmail) is not among them, NeoMail tells them apart. Their pictures go with them, by their bytes: they weigh, and every
window reads this object again and again. So NeomailSettings/get answers them only when `properties` names them, and says
otherwise the state they are at (`signaturesState`, None: never kept). `signatureChoice` is each mailbox's: the names of
the ones its new messages and its replies start with ("": none), or None to start with what its page hands over.

JMAP has no standard for these: a data type of our own in its shape, under SETTINGS, with NeomailSettings/get and
NeomailSettings/set (one object, `singleton`, in each mailbox). Offered in every mailbox of the facade (mailcraft_jmap):
the person reads and writes their own, and in a mailbox they may open (the webmail's rule, `get_account`); nobody reads or
writes another person's.
"""

import hashlib
import json
import string

import frappe

from frappe_webmail import mailcraft_jmap as jmap

SETTINGS = "https://neoffice.me/jmap/neomail-settings"
DOCTYPE = "NeoMail Setting"
SINGLETON = "singleton"
MAX_RULES = 500  # as MailCraft keeps (mailcraft_model::MAX_RULES)
MAX_CATEGORIES = 1_000  # as MailCraft keeps (mailcraft_model::MAX_CATEGORIES)
MAX_SENDERS = 1_000  # each list (mailcraft_model::MAX_JUNK_ENTRIES)
MAX_SENDER = 320  # an address, or a domain
MAX_NAME = 255
MAX_RULES_BYTES = 512 * 1024
MAX_CATEGORIES_BYTES = 256 * 1024
MAX_DONE = 200  # as NeoMail keeps (the web build's kept.rs)
MAX_DONE_TEXT = 1_000  # a Message-ID, a folder's id, a sender, a subject
MAX_DONE_AT = 1 << 41  # seconds: far past any date
MAX_DONE_BYTES = 512 * 1024
# How MailCraft compares two names of signatures: the letters of ASCII alone lose their case (`eq_ignore_ascii_case`).
ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
MAX_SIGNATURES = 100  # as MailCraft keeps (its engine's cmd/signature.rs)
MAX_SIGNATURES_BYTES = 4 * 1024 * 1024  # their pictures with them (MailCraft: 512 KB of pictures in one)
# The record of the person's rules, categories and signatures, which are their whole window's (no Webmail Account is named
# so).
PERSON = "*"
PERSON_FIELDS = {"rules": "rules", "categories": "categories"}
SENDER_FIELDS = {"safeSenders": "safe_senders", "blockedSenders": "blocked_senders"}
MAILBOX_FIELDS = {**SENDER_FIELDS, "done": "done_messages"}
FIELDS = (*PERSON_FIELDS.values(), *MAILBOX_FIELDS.values())
# What an answer says of the signatures without them (`signatures` itself is read only when it is asked for).
SIGNATURE_FIELDS = ("signatures_state", "signature_choice")
PROPERTIES = {
	"id",
	*PERSON_FIELDS,
	*MAILBOX_FIELDS,
	"signatures",
	"signaturesState",
	"signatureChoice",
}


def session_parts(account):
	"""What every mailbox's session adds: the capability, and what its account takes."""
	takes = {"maxRules": MAX_RULES, "maxCategories": MAX_CATEGORIES, "maxSenders": MAX_SENDERS}
	if _keeps_done():
		takes["maxDone"] = MAX_DONE
	if _keeps_signatures():
		takes.update(maxSignatures=MAX_SIGNATURES, maxSignaturesBytes=MAX_SIGNATURES_BYTES)
	return {SETTINGS: {}}, {SETTINGS: takes}


def _record(user, account):
	"""The name of the person's record for `account` (PERSON for their own), or None when there is none yet."""
	return frappe.db.get_value(DOCTYPE, {"user": user, "account": account}, "name")


def _keeps_done():
	"""Whether the records have their field for what was marked done: not on a site whose `bench migrate` is still to run
	after this change, which then neither says nor takes it (NeoMail writes it only where it is said)."""
	return frappe.db.table_exists(DOCTYPE) and frappe.db.has_column(DOCTYPE, "done_messages")


def _keeps_signatures():
	"""As `_keeps_done`, for the signatures and which one a mailbox starts with."""
	return frappe.db.table_exists(DOCTYPE) and frappe.db.has_column(DOCTYPE, "signature_choice")


def _read(user, account):
	name = _record(user, account)
	if not name:
		return {}
	fields = [field for field in FIELDS if field != "done_messages" or _keeps_done()]
	if _keeps_signatures():
		fields += SIGNATURE_FIELDS
	row = frappe.db.get_value(DOCTYPE, name, fields, as_dict=True)
	# (The state is a text of our own, not JSON.)
	return {key: row.get(key) if key == "signatures_state" else _loaded(row.get(key)) for key in fields}


def _signatures_of(user):
	"""The signatures of the person, None when none were ever kept."""
	name = _record(user, PERSON)
	return _loaded(frappe.db.get_value(DOCTYPE, name, "signatures")) if name else None


def _loaded(value):
	if value is None or value == "":
		return None
	if isinstance(value, str):
		try:
			return json.loads(value)
		except ValueError:
			return None
	return value


def _state(person, mailbox):
	"""A state for what the two records hold: it changes when they do."""
	text = json.dumps([person, mailbox], sort_keys=True, default=str)
	return hashlib.sha256(text.encode()).hexdigest()[:16]


def _object(person, mailbox):
	answer = {
		"id": SINGLETON,
		# None: never kept; MailCraft keeps what it has
		"rules": person.get("rules"),
		"categories": person.get("categories"),
		"safeSenders": mailbox.get("safe_senders") or [],
		"blockedSenders": mailbox.get("blocked_senders") or [],
	}
	# Said whenever it is kept, [] when nothing was: NeoMail writes it only to a server that says it
	if _keeps_done():
		answer["done"] = mailbox.get("done_messages") or []
	# As above. The signatures themselves are another question (`properties`): their pictures weigh
	if _keeps_signatures():
		answer["signaturesState"] = person.get("signatures_state") or None
		answer["signatureChoice"] = mailbox.get("signature_choice")
	return answer


def _properties(properties):
	"""The properties a get asks for, or None for all of them (but the signatures, which are only answered by name)."""
	if properties is None:
		return None
	if (
		not isinstance(properties, list)
		or len(properties) > 50
		or not all(isinstance(p, str) and p in PROPERTIES for p in properties)
	):
		raise jmap.JmapError("invalidArguments", "properties")
	return {"id", *properties}


def settings_get(args):
	account = jmap._account(args.get("accountId"))
	user = frappe.session.user
	ids = args.get("ids")
	if ids is not None and (
		not isinstance(ids, list)
		or len(ids) > 50
		or not all(isinstance(i, str) and len(i) <= 255 for i in ids)
	):
		raise jmap.JmapError("invalidArguments", "ids")
	properties = _properties(args.get("properties"))
	person, mailbox = _read(user, PERSON), _read(user, account.name)
	wanted = ids is None or SINGLETON in ids
	answer = _object(person, mailbox)
	if properties is not None:
		if "signatures" in properties and _keeps_signatures():
			answer["signatures"] = _signatures_of(user)
		answer = {key: value for key, value in answer.items() if key in properties}
	return {
		"accountId": args.get("accountId"),
		"state": _state(person, mailbox),
		"list": [answer] if wanted else [],
		"notFound": [i for i in (ids or []) if i != SINGLETON],
	}


def settings_set(args):
	account = jmap._account(args.get("accountId"))
	user = frappe.session.user
	before = _state(_read(user, PERSON), _read(user, account.name))
	if args.get("ifInState") and args["ifInState"] != before:
		raise jmap.JmapError("stateMismatch")
	update = args.get("update") or {}
	if not isinstance(update, dict):
		raise jmap.JmapError("invalidArguments", "update")
	updated, not_updated = {}, {}
	for key, patch in update.items():
		if key != SINGLETON:
			not_updated[str(key)[:50]] = {"type": "notFound"}
			continue
		try:
			person, mailbox = _checked(patch)
		except ValueError as e:
			not_updated[SINGLETON] = {"type": "invalidProperties", "description": str(e)}
			continue
		if person:
			_write(user, PERSON, person)
		if mailbox:
			_write(user, account.name, mailbox)
		updated[SINGLETON] = None
	answer = {
		"accountId": args.get("accountId"),
		"oldState": before,
		"newState": _state(_read(user, PERSON), _read(user, account.name)),
		"created": None,
		"updated": updated or None,
		"destroyed": None,
		"notCreated": None,
		"notUpdated": not_updated or None,
		"notDestroyed": None,
	}
	# The one object is always there: nothing is made, nothing is destroyed
	for asked, said in (("create", "notCreated"), ("destroy", "notDestroyed")):
		given = args.get(asked)
		if given:
			keys = list(given)[:50] if isinstance(given, dict | list) else []
			answer[said] = {str(k)[:50]: {"type": "forbidden"} for k in keys}
	return answer


def _checked(patch):
	"""The person's fields and the mailbox's fields of a patch, checked: ValueError says what is wrong."""
	if not isinstance(patch, dict):
		raise ValueError("the object is not a JSON object")
	unknown = set(patch) - set(PERSON_FIELDS) - set(MAILBOX_FIELDS if _keeps_done() else SENDER_FIELDS)
	if _keeps_signatures():
		unknown -= {"signatures", "signatureChoice"}
	if unknown:
		raise ValueError("unknown properties: " + ", ".join(sorted(str(u)[:40] for u in unknown)[:10]))
	person, mailbox = {}, {}
	if "rules" in patch:
		person["rules"] = _rules(patch["rules"])
	if "categories" in patch:
		person["categories"] = _categories(patch["categories"])
	for key, field in SENDER_FIELDS.items():
		if key in patch:
			mailbox[field] = _senders(patch[key], key)
	if "done" in patch:
		mailbox["done_messages"] = _done(patch["done"])
	if "signatures" in patch:
		person["signatures"] = _signatures(patch["signatures"])
	if "signatureChoice" in patch:
		mailbox["signature_choice"] = _signature_choice(patch["signatureChoice"])
	return person, mailbox


def _size(value):
	return len(json.dumps(value, separators=(",", ":")).encode())


def _rules(rules):
	if not isinstance(rules, list) or len(rules) > MAX_RULES:
		raise ValueError(f"rules: a list of {MAX_RULES} rules at most")
	for rule in rules:
		if (
			not isinstance(rule, dict)
			or not isinstance(rule.get("name", ""), str)
			or len(rule.get("name", "")) > MAX_NAME
		):
			raise ValueError("rules: each rule is an object with a name")
		if not isinstance(rule.get("conditions", []), list) or not isinstance(rule.get("actions", []), list):
			raise ValueError("rules: conditions and actions are lists")
	if _size(rules) > MAX_RULES_BYTES:
		raise ValueError("rules: too large")
	return rules


def _categories(categories):
	if not isinstance(categories, list) or len(categories) > MAX_CATEGORIES:
		raise ValueError(f"categories: a list of {MAX_CATEGORIES} categories at most")
	for category in categories:
		if not isinstance(category, dict):
			raise ValueError("categories: each category is an object")
		name, color = category.get("name"), category.get("color")
		if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME:
			raise ValueError("categories: each category has a name")
		if not (
			isinstance(color, list)
			and len(color) == 3
			and all(isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255 for c in color)
		):
			raise ValueError("categories: a colour is three numbers from 0 to 255")
	if _size(categories) > MAX_CATEGORIES_BYTES:
		raise ValueError("categories: too large")
	return categories


def _senders(senders, key):
	if not isinstance(senders, list) or len(senders) > MAX_SENDERS:
		raise ValueError(f"{key}: a list of {MAX_SENDERS} entries at most")
	kept = []
	for sender in senders:
		if (
			not isinstance(sender, str)
			or not sender.strip()
			or len(sender) > MAX_SENDER
			or any(c.isspace() or ord(c) < 32 for c in sender)
		):
			raise ValueError(f"{key}: each entry is an address or a domain")
		kept.append(sender)
	return kept


def _done(done):
	"""What was marked done in a mailbox: a list of entries, each naming its message by its Message-ID. Kept in its shape,
	nothing else an entry carries, and each message once (as it is named first)."""
	if not isinstance(done, list) or len(done) > MAX_DONE:
		raise ValueError(f"done: a list of {MAX_DONE} entries at most")
	kept = {}
	for entry in done:
		if not isinstance(entry, dict):
			raise ValueError("done: each entry is an object")
		message_id, at = entry.get("messageId"), entry.get("at")
		if not isinstance(message_id, str) or not message_id.strip() or len(message_id) > MAX_DONE_TEXT:
			raise ValueError("done: each entry names its message by its Message-ID")
		if not isinstance(at, int) or isinstance(at, bool) or not 0 <= at < MAX_DONE_AT:
			raise ValueError("done: each entry says when, in seconds")
		for key in ("from", "who", "subject"):
			if not isinstance(entry.get(key, ""), str) or len(entry.get(key, "")) > MAX_DONE_TEXT:
				raise ValueError(f"done: an entry's {key} is a text of {MAX_DONE_TEXT} characters at most")
		kept.setdefault(
			message_id,
			{
				"messageId": message_id,
				"from": entry.get("from", ""),
				"at": at,
				"who": entry.get("who", ""),
				"subject": entry.get("subject", ""),
			},
		)
	kept = list(kept.values())
	if _size(kept) > MAX_DONE_BYTES:
		raise ValueError("done: too large")
	return kept


def _signatures(signatures):
	"""The signatures of the person, in MailCraft's own shape: a list of objects, each with a name of its own (MailCraft
	finds a signature by it, whatever its letter case, ASCII_LOWER), as large together as MAX_SIGNATURES_BYTES."""
	if not isinstance(signatures, list) or len(signatures) > MAX_SIGNATURES:
		raise ValueError(f"signatures: a list of {MAX_SIGNATURES} signatures at most")
	names = set()
	for signature in signatures:
		name = signature.get("name") if isinstance(signature, dict) else None
		if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME:
			raise ValueError("signatures: each signature is an object with a name")
		name = name.strip().translate(ASCII_LOWER)
		if name in names:
			raise ValueError("signatures: each signature has a name of its own")
		names.add(name)
	try:
		size = len(json.dumps(signatures, separators=(",", ":"), allow_nan=False).encode())
	except ValueError:
		raise ValueError("signatures: a number is no JSON number") from None
	if size > MAX_SIGNATURES_BYTES:
		raise ValueError("signatures: too large")
	return signatures


def _signature_choice(choice):
	"""Which signatures a mailbox starts with: {"new", "reply"}, each a signature's name or "" for none; None to start with
	what its page hands over. (A name no signature has is NeoMail's to put right: it then starts with the page's.)"""
	if choice is None:
		return None
	if (
		not isinstance(choice, dict)
		or set(choice) != {"new", "reply"}
		or not all(isinstance(name, str) and len(name) <= MAX_NAME for name in choice.values())
	):
		raise ValueError("signatureChoice: the names of two signatures, new and reply")
	return choice


def _write(user, account, fields):
	name = _record(user, account)
	values = {field: json.dumps(value) for field, value in fields.items()}
	if "signatures" in values:
		# Read in place of them by every window, again and again (`_object`), and part of what `ifInState` compares.
		values["signatures_state"] = hashlib.sha256(values["signatures"].encode()).hexdigest()[:16]
	if not name:
		try:
			frappe.get_doc({"doctype": DOCTYPE, "user": user, "account": account, **values}).insert(
				ignore_permissions=True
			)
		except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
			# Two first writes at once (two windows): the other one made the record, this one changes it
			frappe.db.rollback()
			name = _record(user, account)
	if name:
		frappe.db.set_value(DOCTYPE, name, values)
	frappe.db.commit()  # nosemgrep: the answer says it is kept


METHODS = {
	"NeomailSettings/get": settings_get,
	"NeomailSettings/set": settings_set,
}


def on_user_trash(doc, method=None):
	"""A person deleted takes what NeoMail kept of their window with them."""
	if frappe.db.table_exists(DOCTYPE):
		frappe.db.delete(DOCTYPE, {"user": doc.name})


def on_account_trash(doc, method=None):
	"""A mailbox deleted takes everybody's lists of it with it."""
	if frappe.db.table_exists(DOCTYPE):
		frappe.db.delete(DOCTYPE, {"account": doc.name})
