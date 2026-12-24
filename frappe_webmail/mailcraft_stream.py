# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""
The stream of the messages of a mailbox, for NeoMail's tabs: Principal, Notifications, Newsletters (28.10.2026).

JMAP has no standard for it: a method of our own, `NeomailStream/get`, under the capability STREAM, on the pattern of
`mailcraft_settings` (NeomailSettings). NeoMail's hosting page asks, for the messages its list shows, which kind of sender wrote
each; this answers `{id, stream, source}` for each, where `stream` is `person`, `notification` or `newsletter` and `source` says how
it was settled (`headers`, `model`, `default`).

The work is stream.py's: the headers first, the box's small model for what they do not settle, a person for what nothing settles.
This module is the part that reads the mailbox and keeps the answer:

- **Nothing is written to the mailbox.** The messages are read (envelope, a few header fields, the first words of the body of the
  ones the headers do not settle), never changed; the answer is recomputed or read from the cache.
- **The cache holds the kind and how it was settled, never a word of a message**, under a hash of the mailbox, the folder, its
  UIDVALIDITY and the uid: a message does not change, and a folder that was recreated has another validity.
- **A reply is never kept waiting.** The model has FOUR SECONDS for a window of messages; what it has not answered by then comes back
  in `pending`, and the next ask (a few seconds later) finds it in the cache. Only a background job, which nobody waits for,
  listens longer (`ASK_S`).
- **A message is asked of the model once, and a mailbox has one line to it** (24.12.2026, neoffice-maintenance#4261: about two asks a
  message were sent). Three asks at a time (`Line`), which is what the box takes for this whole class: the page that asks again, the
  phone and the job never ask beside each other; who does not hold the line waits for the answers of who does.
- **A mailbox is finished without anybody looking.** What the model has not answered is owed (`Line.leave`) until it is: a job asks
  for a minute, then queues the next one behind the other jobs, with the page open or closed. While the model rests nobody is
  queued: the app's minute hand (`tick`) takes the mailbox up again.
- **A model that gives no answer (busy, too slow, out of reach) is not a model that is not sure.** The box serves the people who talk
  to Nora first, so at a busy hour most asks come back without an answer. Nothing is kept of the message, which stays `pending`
  and owed, and nobody asks for a while: three seconds, twice as long at each silence in a row, five minutes at most; the first
  answer ends it. Read and not sure, it is a person's, kept as long as any other answer.
- **Only where the site asks for it**: `nora_decide_mail` = `on` (the box's decisions, nora.api.decide). Elsewhere the capability is
  not offered, and the method answers `unknownMethod`.

A person may correct a tab (19.11.2026, neoffice-maintenance#3142): `NeomailStream/set {accountId, corrections: [{id, stream,
sender?}]}`, offered wherever the tabs are (the capability then says `correct: true`; its own site key,
`nora_decide_mail_feedback`, is retired since 29.11.2026, neoffice-maintenance#3474, and nothing reads it). The
message moves at once (`source: person`), for this person and this mailbox; with `sender: true` (the person said yes to « the
next ones from this sender too », as Gmail asks), so do this sender's other messages and the next ones. Both are kept in their
NeoMail Setting of the mailbox (`sender_streams`: a hash of the sender's address, or `m:` and a hash of the message's place, and
the tab; never an address), the message's own choice before the sender's, and win over the headers and the model, on this window
and on the phone's Mail tab. Then, in a background job, the sender, the subject and the first words (what the model reads) go to
the box as a person's correction (nora.api.decide.feedback): one vote in its memory of senders, and what vega's Learner learns
from; a message already put under that tab is not told again.
"""

import hashlib
import json
import pickle
import secrets
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import frappe
from frappe import _

from frappe_webmail import mailcraft_jmap as jmap
from frappe_webmail import stream

STREAM = "https://neoffice.me/jmap/neomail-stream"
MAX_IDS = 200  # a window of the list (the client asks for 200 emails at once)
BUDGET_S = 4.0  # what a person waits for, at most, and how long an ask of their page listens
# How long an ask of a job listens: the box goes on with a mail when nobody does, and its answer is worth keeping. Measured beside
# three agents and a chat: an answer in 4.3 s at most, once it is served; 3.5 s in the box's line before, when others hold it.
ASK_S = 8.0
JOB_BUDGET_S = 60  # the turn of a job; what is left then is for the next one, behind the queue's other jobs
JOB_TIMEOUT_S = 120
WORKERS = 3  # the asks a mailbox has at once: what the box takes for this class (a fourth waits in line, then is refused)
BATCH = 100  # the messages whose words are read at once before they are asked about
CACHE_S = (
	30 * 24 * 3600
)  # settled by the headers, or read by the model (sure or not): a message does not change
DEFAULT_CACHE_S = 3600  # no model on this site, or a text it does not take: another look later
LINE_S = 150  # the line of a mailbox, when its holder died: more than a job may run
NOTE_S = 24 * 3600  # that a message waits for the model, with its sender's hash: not read again meanwhile
OWED_S = 24 * 3600  # what a mailbox is owed, since the last time somebody looked at it
MAX_OWED = 2_000  # and how many messages of it, the newest
MAX_MAILBOXES = 50  # the mailboxes the minute hand queues a job for
POLL_S = 0.2  # between two looks at the answers that come
REST_S = 3  # how long nobody asks a model that gave no answer; twice as long at each silence in a row
REST_MAX_S = 300
LONG_REST_S = 15  # a job waits a shorter rest out, and gives its worker back for a longer one
REFUSED = (400, 413, 422, "label")  # the box answered, and does not take this text: no silence
SOURCES = ("headers", "model", "default", "person")
STREAMS = ("person", "notification", "newsletter")
# A person's corrections: the record field, how many choices (messages and senders) a mailbox keeps (the newest)
PREFS_DOCTYPE = "NeoMail Setting"
PREFS_FIELD = "sender_streams"
MAX_PREFS = 1_000


def enabled():
	"""Whether this site offers the tabs: `nora_decide_mail` = on in its site configuration."""
	return str(frappe.conf.get("nora_decide_mail") or "").strip().lower() == "on"


def corrections_enabled():
	"""Whether a person may correct a tab here: the tabs, and the record field migrated (no site key since 29.11.2026)."""
	return bool(
		enabled()
		and frappe.db.table_exists(PREFS_DOCTYPE)
		and frappe.db.has_column(PREFS_DOCTYPE, PREFS_FIELD)
	)


def session_parts(account):
	"""What every mailbox's session adds: the capability, where the site offers it."""
	if not enabled():
		return {}, {}
	takes = {"maxIds": MAX_IDS}
	if corrections_enabled():
		takes["correct"] = True
	return {STREAM: {}}, {STREAM: takes}


def sender_hash(address):
	"""What stands for a sender in the cache and in a person's choices: a hash of the address, never the address."""
	return hashlib.sha256(str(address or "").strip().lower().encode()).hexdigest()[:20]


def message_key(folder, validity, uid):
	"""What stands for a message in a person's choices (beside the senders' hashes): its place in the mailbox, hashed."""
	text = f"{folder}\x00{int(validity)}\x00{int(uid)}"
	return "m:" + hashlib.sha256(text.encode()).hexdigest()[:20]


def _prefs(user, account_name):
	"""{sender hash or message key: stream} of this person in this mailbox, {} without any or where no one may correct."""
	if not corrections_enabled():
		return {}
	value = frappe.db.get_value(PREFS_DOCTYPE, {"user": user, "account": account_name}, PREFS_FIELD)
	try:
		prefs = json.loads(value) if isinstance(value, str) and value else (value or {})
	except ValueError:
		return {}
	return (
		{k: v for k, v in prefs.items() if isinstance(k, str) and v in STREAMS}
		if isinstance(prefs, dict)
		else {}
	)


def _chosen(prefs, message, sender):
	"""The person's choice for this message, else for its sender, else none."""
	return prefs.get(message) or prefs.get(sender or "")


def _apply(entry, prefs, message=""):
	"""The entry as the person sees it: their choice for this message, else for this sender, wins."""
	chosen = _chosen(prefs, message, entry.get("from"))
	return {**entry, "stream": chosen, "source": "person"} if chosen else entry


# ---------------------------------------------------------------------------------------------------------------
# The seams: what reads the mailbox, the cache, the model (replaced in the tests)
# ---------------------------------------------------------------------------------------------------------------


def _cache():
	return frappe.cache()


def _key(account_name, folder, validity, uid):
	text = f"{account_name}\x00{folder}\x00{int(validity)}\x00{int(uid)}"
	return "neomail_stream:" + hashlib.sha256(text.encode()).hexdigest()[:40]


def _model(seconds):
	"""`ask(text)` of the box's decisions, which listens `seconds`, or None where nora is not installed or has no way to reach the
	box. Called in the request's own thread (it reads the site's configuration); the function it gives is pure and runs in worker
	threads."""
	try:
		from nora.api import decide
	except Exception:
		return None
	url, key = decide._endpoint()
	if not url:
		return None

	def ask(text):
		answer = decide._post(url, key, "mail_stream", text, seconds)
		error = answer.get("_error")
		if error in REFUSED:
			return {"refused": error}
		return None if error else answer

	return ask


def _count(outcome, amount=1):
	"""The numbers of the try-out page (nora.api.decide.counters), where nora is there."""
	try:
		from nora.api import decide

		decide.count("mail", outcome, amount)
	except Exception:
		pass


def _pause(seconds):
	"""Let a rest of the model pass, in a thread that asks (replaced in the tests)."""
	time.sleep(seconds)


class Shelf:
	"""What is known of some messages of a folder: the answers, and the note that one waits for the model.

	Plain Redis under names made beforehand, here and in `Line`: the threads that ask use both and have no frappe, on purpose
	(with a site, nora's door of the paid calls would count each message against the person's monthly allowance)."""

	def __init__(self, account_name, folder, validity, uids):
		self.cache = cache = _cache()
		self.entries = {uid: cache.make_key(_key(account_name, folder, validity, uid)) for uid in uids}
		self.waits = {uid: name + b":waits" for uid, name in self.entries.items()}

	def _of(self, names, uids):
		values = self.cache.mget([names[uid] for uid in uids]) if uids else []
		return {uid: value for uid, value in zip(uids, values, strict=True) if value is not None}

	def answers(self, uids):
		"""{uid: entry} of those that are settled."""
		found = {uid: pickle.loads(value) for uid, value in self._of(self.entries, uids).items()}
		# A person's choice is never the mailbox's (#3151): an entry of that source, written before, is read again.
		return {uid: entry for uid, entry in found.items() if entry.get("source") != "person"}

	def keep(self, uid, entry, seconds=CACHE_S):
		self.cache.set(self.entries[uid], pickle.dumps(entry), ex=seconds)

	def note(self, uid, sender):
		"""This message waits for the model: its sender's hash is what an ask still needs of it (the person's choices)."""
		self.cache.set(self.waits[uid], sender, ex=NOTE_S)

	def noted(self, uids):
		"""{uid: its sender's hash} of the messages that wait: the mailbox is not read again to say so."""
		return {uid: value.decode() for uid, value in self._of(self.waits, uids).items()}

	def forget(self, *uids):
		if uids:
			self.cache.delete(*[self.waits[uid] for uid in uids])


class Line:
	"""The one line of a mailbox to the model: who holds it asks, WORKERS at a time, and the others wait for the answers. With it,
	what the mailbox is still owed, and the rest of a model that gave no answer (the whole site's: there is one box).

	The line is a key that only its holder frees, or its lifetime when the holder died."""

	OWED = "neomail_stream:owed"  # the mailboxes the minute hand looks at

	def __init__(self, account_name):
		self.cache = cache = _cache()
		self.account_name = account_name
		self.token = secrets.token_hex(8)
		self.job_id = "neomail_stream:" + hashlib.sha256(account_name.encode()).hexdigest()[:24]
		self.held = cache.make_key(self.job_id + ":line")
		self.left = cache.make_key(self.job_id + ":left")
		self.mailboxes = cache.make_key(self.OWED)
		self.rest = cache.make_key("neomail_stream:rest")
		self.silences = cache.make_key("neomail_stream:silences")

	def take(self, wait=0):
		"""Whether the line is this holder's from now on; `wait` is how long to wait for the one who has it."""
		end = time.monotonic() + wait
		while not self.cache.set(self.held, self.token, nx=True, ex=LINE_S):
			if time.monotonic() >= end:
				return False
			time.sleep(POLL_S)
		return True

	def busy(self):
		return self.cache.get(self.held) is not None

	def release(self):
		if self.cache.get(self.held) == self.token.encode():
			self.cache.delete(self.held)

	# What the mailbox is owed: places of messages (a folder, its validity, a uid), never a word of one

	@staticmethod
	def _place(folder, validity, uid):
		return f"{int(validity)}:{int(uid)}:{folder}"

	def leave(self, folder, validity, uids):
		"""These messages are owed an answer: the newest MAX_OWED of the mailbox are kept."""
		self.cache.zadd(self.left, {self._place(folder, validity, uid): int(uid) for uid in uids})
		self.cache.zremrangebyrank(self.left, 0, -(MAX_OWED + 1))
		self.cache.expire(self.left, OWED_S)
		self.cache.zadd(self.mailboxes, {self.account_name: time.time()})

	def settled(self, folder, validity, uids):
		"""These are owed nothing any more: answered, or gone."""
		if uids:
			self.cache.zrem(self.left, *[self._place(folder, validity, uid) for uid in uids])

	def owed(self, limit):
		"""[(folder, validity, uid)], the newest first."""
		places = [place.decode().split(":", 2) for place in self.cache.zrevrange(self.left, 0, limit - 1)]
		return [(folder, int(validity), int(uid)) for validity, uid, folder in places]

	def forget(self):
		"""Nothing is owed to this mailbox: the minute hand does not look at it any more."""
		self.cache.delete(self.left)
		self.cache.zrem(self.mailboxes, self.account_name)

	# A model that gave no answer

	def resting(self):
		"""How long the model is still left alone after it gave no answer, in seconds: 0 when it may be asked."""
		return max(0, self.cache.pttl(self.rest)) / 1000

	def silent(self):
		"""The model gave no answer: nobody asks it for a while, longer at each silence in a row."""
		if not self.cache.set(self.rest, "1", nx=True, ex=REST_S):
			return  # said already by another thread or another request
		times = int(self.cache.incr(self.silences))
		self.cache.expire(self.silences, 4 * REST_MAX_S)
		self.cache.expire(self.rest, min(REST_MAX_S, REST_S * 2 ** min(times - 1, 10)))

	def answered(self):
		"""The box serves again, whatever an ask beside this one was told."""
		self.cache.delete(self.silences, self.rest)


def _read(account, folder, validity, uids):
	"""({uid: {name, address, subject, headers}}, gone) of the messages of `folder`: the envelope and the header fields the
	headers stage reads, nothing marked read. `gone` says the folder is not the one the ids name any more (recreated, or
	deleted): its ids are not found."""
	webmail = jmap.webmail
	messages = {}
	with webmail.imap_session(account) as client:
		if jmap._select(client, folder) != validity:
			return {}, True
		data = client.fetch(list(uids), ["ENVELOPE"])
		headers = stream.fetch_headers(client, uids)
		for uid in uids:
			envelope = (data.get(uid) or {}).get(b"ENVELOPE")
			if envelope is None:
				continue
			sender = envelope.from_[0] if envelope.from_ else None
			messages[uid] = {
				"name": webmail.decode_mime_header(sender.name) if sender and sender.name else "",
				"address": webmail.format_address(sender) if sender else "",
				"subject": webmail.decode_mime_header(envelope.subject),
				"headers": headers.get(uid, {}),
			}
	return messages, False


def _previews(account, folder, validity, uids):
	"""{uid: the first words of the body} for these messages: asked only for the ones the headers do not settle."""
	webmail = jmap.webmail
	with webmail.imap_session(account) as client:
		if jmap._select(client, folder) != validity:
			return {}
		data = client.fetch(list(uids), ["BODYSTRUCTURE"])
		return webmail._list_previews(client, data)


# ---------------------------------------------------------------------------------------------------------------
# Asking the model, by who holds the line
# ---------------------------------------------------------------------------------------------------------------


def _ask_all(account, folder, validity, uids, messages, ask, shelf, line, deadline, stay=False):
	"""The model's answers for these messages, WORKERS at a time until `deadline` (time.monotonic()), each put on the shelf as it
	comes. `messages` are the ones read already; the others are read here. The list of the asks that got no answer.

	A request (`stay` false) starts them and goes on: it reads the answers on the shelf, and the line is given up by the last
	thread, since what the model is reading at the deadline is still being asked. A job stays until they end, keeps the line,
	and waits a short rest out."""
	silences = []
	try:
		known = shelf.answers(uids)  # settled since somebody looked
		line.settled(folder, validity, list(known))
		uids = [uid for uid in uids if uid not in known]
		if unread := [uid for uid in uids if uid not in messages]:
			read, gone = _read(account, folder, validity, unread)
			missing = uids if gone else [uid for uid in unread if uid not in read]
			line.settled(folder, validity, missing)
			shelf.forget(*missing)
			messages = {**messages, **read}
			uids = [uid for uid in uids if uid not in missing]
		previews = _previews(account, folder, validity, uids) if uids else {}
		todo = deque((uid, {**messages[uid], "preview": previews.get(uid, "")}) for uid in uids)
		asking = [None] * min(
			WORKERS, len(todo)
		)  # one place for each thread: the last one out gives the line up
	except Exception:
		line.release()
		raise

	def one_after_the_other():
		try:
			while (left := deadline - time.monotonic()) > 0:
				if rest := line.resting():
					if not stay or rest >= min(left, LONG_REST_S):
						return
					_pause(rest)
					continue
				try:
					uid, message = todo.popleft()
				except IndexError:
					return
				entry, seconds = _answer(message, ask)
				if entry:
					shelf.keep(uid, entry, seconds)
					line.answered()
					line.settled(folder, validity, [uid])
				else:
					silences.append(uid)
					line.silent()
					todo.append((uid, message))
		finally:
			asking.pop()
			if not asking and not stay:
				line.release()

	if asking:
		pool = ThreadPoolExecutor(max_workers=len(asking))
		for _place in list(asking):
			pool.submit(one_after_the_other)
		pool.shutdown(wait=stay)
	elif not stay:
		line.release()
	return silences


def _answer(message, ask):
	"""(what the model makes of one message, how long it is kept), None when it gave no answer. In a thread, without frappe."""
	try:
		decided = stream.decide(message, ask)
	except Exception:
		return None, 0
	if not decided["stream"]:
		return None, 0
	sender = sender_hash(message.get("address"))
	entry = {"stream": decided["stream"], "source": decided["source"], "from": sender}
	return entry, DEFAULT_CACHE_S if decided["again"] else CACHE_S


# ---------------------------------------------------------------------------------------------------------------
# The method
# ---------------------------------------------------------------------------------------------------------------


def stream_get(args):
	"""`NeomailStream/get {accountId, ids}` → `{list: [{id, stream, source}], notFound, pending}`; `pending` are the ids the model
	has not answered within the budget: ask them again in a few seconds."""
	if not enabled():
		raise jmap.JmapError("unknownMethod", "NeomailStream/get")
	account = jmap._account(args.get("accountId"))
	ids = args.get("ids")
	if (
		not isinstance(ids, list)
		or not ids
		or len(ids) > MAX_IDS
		or not all(isinstance(i, str) and len(i) <= 255 for i in ids)
	):
		raise jmap.JmapError("invalidArguments", "ids")
	folders, not_found = jmap._by_folder(ids)
	listed, pending = [], []
	deadline = time.monotonic() + BUDGET_S
	ask = _model(BUDGET_S)
	prefs = _prefs(_who(), account.name)
	for folder, wanted in folders.items():
		by_validity = {}
		for jid, validity, uid in wanted:
			by_validity.setdefault(validity, []).append((jid, uid))
		for validity, items in by_validity.items():
			results, waiting = _window(
				account, folder, validity, [uid for _jid, uid in items], ask, prefs, deadline
			)
			for jid, uid in items:
				if uid in results:
					entry = _apply(results[uid], prefs, message_key(folder, validity, uid))
					listed.append({"id": jid, "stream": entry["stream"], "source": entry["source"]})
				elif uid in waiting:
					pending.append(jid)
				else:
					not_found.append(jid)  # the message is gone from the folder, or the folder is
	return {
		"accountId": args.get("accountId"),
		"state": "0",
		"list": listed,
		"notFound": not_found,
		"pending": pending,
	}


def _window(account, folder, validity, uids, ask, prefs, deadline):
	"""({uid: entry}, {uid still waiting}) for these messages of a folder; those in neither are not there any more.

	The headers' answer for every message that has one, then the model's for the rest: asked here when the line of the mailbox is
	free, awaited until `deadline` when somebody else holds it. What it has not answered by then is owed to the mailbox."""
	shelf = Shelf(account.name, folder, validity, uids)
	results = shelf.answers(uids)
	senders = shelf.noted([uid for uid in uids if uid not in results])
	fresh = [uid for uid in uids if uid not in results and uid not in senders]
	messages, gone = _read(account, folder, validity, fresh) if fresh else ({}, False)
	if gone:
		return results, set()
	for uid, message in messages.items():
		senders[uid] = sender_hash(message.get("address"))
		first = stream.of_headers(message.get("headers") or {}, message.get("address", ""))
		if first["stream"]:
			results[uid] = {"stream": first["stream"], "source": "headers", "from": senders[uid]}
			shelf.keep(uid, results[uid])
	waiting = []
	for uid, sender in senders.items():
		# A message or a sender this person chose a tab for is answered by their choice, without the model: nothing is
		# cached of it, since the cache is the mailbox's and the choice is theirs alone (#3151).
		if tab := _chosen(prefs, message_key(folder, validity, uid), sender):
			results[uid] = {"stream": tab, "source": "person", "from": sender}
		elif uid in results:
			continue
		elif ask is None:
			results[uid] = {"stream": "person", "source": "default", "from": sender}
			shelf.keep(uid, results[uid], DEFAULT_CACHE_S)
			_count("unavailable")
		else:
			waiting.append(uid)
			if uid in messages:
				shelf.note(uid, sender)
	_count("asked", sum(1 for uid in messages if results.get(uid, {}).get("source") != "person"))
	if not waiting:
		return results, set()
	line = Line(account.name)
	line.leave(folder, validity, waiting)
	silences = []
	if not line.resting() and line.take():
		newest = sorted(waiting, reverse=True)[:BATCH]
		silences = _ask_all(account, folder, validity, newest, messages, ask, shelf, line, deadline)
	while True:
		busy = line.busy()  # before the answers: the last one is on the shelf when the line is given up
		answers = shelf.answers(waiting)
		pause = min(POLL_S, deadline - time.monotonic())
		if len(answers) == len(waiting) or not busy or pause <= 0:
			break
		time.sleep(pause)
	if silences:
		_count("unavailable", len(silences))
	still = set(waiting) - set(answers)
	if still and not line.resting():
		_finish_later(line)
	return {**results, **answers}, still


def _job_busy(job_id):
	"""Whether this job waits for a worker or runs (replaced in the tests)."""
	from frappe.utils.background_jobs import is_job_enqueued

	return is_job_enqueued(job_id)


def _finish_later(line, turn=None):
	"""What the mailbox is owed, for a background job: one for a mailbox, whoever asks and however often.

	Two names in turn, since a job that is still running queues the next one: `turn` is the name it gives."""
	names = [f"{line.job_id}:{number}" for number in (0, 1)]
	try:
		if turn is None:
			if any(_job_busy(name) for name in names):
				return
			turn = 0
		frappe.enqueue(
			"frappe_webmail.mailcraft_stream.finish",
			queue="short",
			timeout=JOB_TIMEOUT_S,
			job_id=names[turn],
			deduplicate=True,
			account_name=line.account_name,
			turn=turn,
		)
	except Exception:
		frappe.log_error("NeoMail stream: the job could not be queued", frappe.get_traceback())


def _who():
	"""The person asking (replaced in the tests)."""
	return frappe.session.user


def _as_owner(account_name):
	"""The mailbox, opened as its owner whoever's ask is being finished (the minute hand is nobody's), or None when it is gone,
	closed, or not theirs to open any more (replaced in the tests)."""
	owner = frappe.db.get_value("Webmail Account", account_name, "user")
	if not owner:
		return None
	frappe.set_user(owner)
	try:
		return jmap.webmail.get_account(account_name)
	except Exception:
		return None


def finish(account_name, turn=0):
	"""The background job: what the mailbox is owed, the newest first, for JOB_BUDGET_S at most. What is left when the time is up is
	for the next turn, queued behind the others; when the model gives no answer for long, for the minute hand, after the rest."""
	line, account, ask = Line(account_name), _as_owner(account_name), _model(ASK_S)
	if not account or not ask:
		line.forget()
		return
	if not line.take(wait=2 * BUDGET_S):
		return  # somebody is asking for this mailbox: the next minute sees what they left
	deadline = time.monotonic() + JOB_BUDGET_S
	silences = 0
	try:
		while time.monotonic() < deadline and (owed := line.owed(BATCH)):
			folders = {}
			for folder, validity, uid in owed:
				folders.setdefault((folder, validity), []).append(uid)
			for (folder, validity), uids in folders.items():
				shelf = Shelf(account.name, folder, validity, uids)
				silences += len(
					_ask_all(account, folder, validity, uids, {}, ask, shelf, line, deadline, stay=True)
				)
			if line.resting():
				break  # a long rest, or one longer than the time that was left
	except Exception:
		line.forget()  # a mailbox that cannot be read is said once, not every minute: the next ask of a person owes it again
		raise
	finally:
		line.release()
		if silences:
			_count("unavailable", silences)
	if line.owed(1) and line.resting() <= LONG_REST_S:
		_finish_later(line, 1 - turn)


def tick():
	"""Every minute (neomail_snooze.tick, the app's minute hand): one job for each mailbox that is still owed answers. One look at
	Redis when none is, and none while the model rests."""
	if not enabled():
		return
	names = [name.decode() for name in _cache().zrevrange(_cache().make_key(Line.OWED), 0, MAX_MAILBOXES - 1)]
	for name in names:
		line = Line(name)
		if line.resting():
			return
		if line.owed(1):
			_finish_later(line)
		else:
			line.forget()


# ---------------------------------------------------------------------------------------------------------------
# The phone's Mail tab: the same answer, named by the folder and the UIDs its list holds
# ---------------------------------------------------------------------------------------------------------------


def _validity(account, folder):
	"""The UIDVALIDITY of `folder`, or None when it cannot be opened (replaced in the tests)."""
	with jmap.webmail.imap_session(account) as client:
		return jmap._select(client, folder)


def _uids_of(uids):
	"""The UIDs a call names: a JSON list, or numbers separated by commas; at most MAX_IDS."""
	if isinstance(uids, str):
		text = uids.strip()
		uids = frappe.parse_json(text) if text.startswith("[") else [u for u in text.split(",") if u.strip()]
	try:
		wanted = [int(u) for u in uids or []]
	except (TypeError, ValueError):
		frappe.throw(_("The messages asked for are not valid."), frappe.ValidationError)
	if len(wanted) > MAX_IDS or any(u <= 0 for u in wanted):
		frappe.throw(
			_("At most {0} messages can be asked for at once.").format(MAX_IDS), frappe.ValidationError
		)
	return list(dict.fromkeys(wanted))


@frappe.whitelist()
def get_streams(
	account_name, folder="INBOX", uids=None
):  # permission-check: ok jmap.webmail.get_account refuses a portal account and a mailbox that is not the caller's
	"""The kind of sender of these messages of a folder, for the groups of the phone's Mail tab (Notifications and
	Newsletters at the foot of each day, as NeoMail has them): `{enabled, streams: {uid: stream}, pending: [uid]}`.

	The same work as NeomailStream/get (the cache, the headers, the model, the job that finishes what is pending), named by
	the folder and the UIDs the phone's list holds instead of NeoMail's ids: the phone does not know the UIDVALIDITY of each
	mailbox of « Toutes les boîtes ». `pending` are the messages the model has not answered yet: ask them again in a few
	seconds. Where the site does not offer the tabs, `enabled` is false and nothing is read."""
	if not enabled():
		return {"enabled": False, "streams": {}, "pending": []}
	wanted = _uids_of(uids)
	account = jmap.webmail.get_account(account_name)
	validity = _validity(account, folder) if wanted else None
	if not validity:
		return {"enabled": True, "streams": {}, "pending": []}
	ids = {jmap.email_id(folder, validity, uid): uid for uid in wanted}
	answer = stream_get({"accountId": "A" + jmap._b64(account.name), "ids": list(ids)})
	return {
		"enabled": True,
		"streams": {str(ids[e["id"]]): e["stream"] for e in answer["list"] if e["id"] in ids},
		"pending": [ids[jid] for jid in answer["pending"] if jid in ids],
	}


# ---------------------------------------------------------------------------------------------------------------
# A person's corrections
# ---------------------------------------------------------------------------------------------------------------


def stream_set(args):
	"""`NeomailStream/set {accountId, corrections: [{id, stream, sender?}]}` → `{accountId, updated, notUpdated}`: the person
	put these messages under these tabs, for them and this mailbox; with `sender: true`, their senders' others and next ones too.
	The box is told of each message the first time it is put under a tab."""
	if not corrections_enabled():
		raise jmap.JmapError("unknownMethod", "NeomailStream/set")
	account = jmap._account(args.get("accountId"))
	corrections = args.get("corrections")
	if (
		not isinstance(corrections, list)
		or not corrections
		or len(corrections) > MAX_IDS
		or not all(
			isinstance(c, dict)
			and isinstance(c.get("id"), str)
			and len(c["id"]) <= 255
			and c.get("stream") in STREAMS
			and isinstance(c.get("sender", False), bool)
			for c in corrections
		)
	):
		raise jmap.JmapError("invalidArguments", "corrections")
	wanted = {c["id"]: (c["stream"], c.get("sender", False)) for c in corrections}
	folders, not_found = jmap._by_folder(list(wanted))
	before = _prefs(_who(), account.name)
	updated, chosen = [], {}
	for folder, ids in folders.items():
		by_validity = {}
		for jid, validity, uid in ids:
			by_validity.setdefault(validity, []).append((jid, uid))
		for validity, items in by_validity.items():
			messages, gone = _read(account, folder, validity, [uid for _jid, uid in items])
			taught = []
			for jid, uid in items:
				message = messages.get(uid)
				if gone or message is None:
					not_found.append(jid)
					continue
				# The choice is kept for this person alone (`_keep_choices`), and `stream_get` applies it: never in the cache,
				# which is the mailbox's and is read by everyone the mailbox is shared with (#3151).
				(tab, whole_sender), key = wanted[jid], message_key(folder, validity, uid)
				if before.get(key) != tab:
					taught.append(
						(uid, tab)
					)  # not twice for the same message under the same tab (the « yes » after it)
				chosen[key] = tab
				if whole_sender:
					chosen[sender_hash(message.get("address"))] = tab
				updated.append(jid)
			if taught:
				_teach_later(account.name, folder, validity, taught)
	if chosen:
		_keep_choices(_who(), account.name, chosen)
	_count("corrected", len(updated))
	return {
		"accountId": args.get("accountId"),
		"updated": updated,
		"notUpdated": {jid: {"type": "notFound", "description": "no such message"} for jid in not_found},
	}


def _keep_choices(user, account_name, chosen):
	"""The person's choice for these messages and senders in this mailbox: the newest win, MAX_PREFS kept."""
	from frappe_webmail import mailcraft_settings

	prefs = _prefs(user, account_name)
	for sender, tab in chosen.items():
		prefs.pop(sender, None)
		prefs[sender] = tab
	prefs = dict(list(prefs.items())[-MAX_PREFS:])
	mailcraft_settings._write(user, account_name, {PREFS_FIELD: prefs})


def _teach_later(account_name, folder, validity, taught):
	"""The box hears of the corrections in a background job: reading the messages again takes the mail server's time."""
	try:
		frappe.enqueue(
			"frappe_webmail.mailcraft_stream.teach",
			queue="short",
			timeout=120,
			account_name=account_name,
			folder=folder,
			validity=validity,
			taught=[[int(uid), tab] for uid, tab in taught],
		)
	except Exception:
		frappe.log_error("NeoMail stream: a correction could not be queued", frappe.get_traceback())


def teach(account_name, folder, validity, taught):
	"""The background job: what the model reads of each corrected message, to the box with the person's tab."""
	try:
		from nora.api import decide
	except Exception:
		return
	account = jmap.webmail.get_account(account_name)
	uids = [uid for uid, _tab in taught]
	messages, gone = _read(account, folder, validity, uids)
	if gone:
		return
	previews = _previews(account, folder, validity, uids)
	for uid, tab in taught:
		message = messages.get(uid)
		if not message:
			continue
		text = stream.model_text(
			message.get("name"), message.get("address"), message.get("subject"), previews.get(uid, "")
		)
		decide.feedback("mail_stream", text, tab)


METHODS = {"NeomailStream/get": stream_get, "NeomailStream/set": stream_set}
