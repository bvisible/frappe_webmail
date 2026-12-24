# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""NeomailStream (mailcraft_stream.py): each message is asked of the model ONCE (neoffice-maintenance#4261).

A mailbox opened for the first time sent about two asks per message: the page asked again what a job was already asking, two jobs
could hold the same messages, and an answer that came after the reply was lost. And a model that did not answer (busy, too slow,
out of reach) was taken for one that had read the message and was not sure. Same seams as test_mailcraft_stream.py: no network, no
database."""

import sys
import threading
import time
from collections import Counter
from types import SimpleNamespace

import frappe
import pytest

from frappe_webmail import mailcraft_jmap as jmap
from frappe_webmail import mailcraft_stream as ms
from frappe_webmail.tests.test_mailcraft_stream import (  # the fixtures are used by their names (request.getfixturevalue)
	ACCOUNT,
	_ask,
	_correct,
	_ids,
	_message,
	box,
	corrections,
	phone,
)

SILENT = None  # what `ask` gives when the box did not answer
READER = ms._model  # the real one: the fixtures put a recorder in its place


@pytest.fixture
def full(request, monkeypatch):
	"""The mailbox with thirty messages only the model can settle (10 to 39), and its job playable by hand."""
	base = request.getfixturevalue("box")
	base.messages.update({uid: _message(f"person{uid}@exemple.ch") for uid in range(10, 40)})
	monkeypatch.setattr(jmap.webmail, "get_account", lambda name: ACCOUNT)
	return base


def _play_jobs(site):
	"""Run what was queued, as the worker does: one after the other, each a process of its own."""
	jobs, site.enqueued = site.enqueued, []
	for _args, kwargs in jobs:
		site.cache.local.clear()
		ms.finish(**{k: kwargs[k] for k in kwargs if k not in ("queue", "timeout", "job_id", "deduplicate")})


def _until(condition, seconds=3.0):
	end = time.monotonic() + seconds
	while not condition() and time.monotonic() < end:
		time.sleep(0.01)
	assert condition()


def _asked_of(site):
	"""{sender: how many times the model was asked about their message}"""
	return Counter(text.split("<", 1)[1].split(">", 1)[0] for text in site.asked)


# ---- one ask per message --------------------------------------------------------------------------------------------------


def test_the_page_the_job_and_a_second_ask_ask_the_model_once_for_each_message(full, monkeypatch):
	full.delay = 0.03
	monkeypatch.setattr(ms, "BUDGET_S", 0.07)
	ids = _ids(*range(10, 40))
	assert _ask(ids)["pending"], "the model had not the time for thirty messages"
	_ask(ids)  # the page asks again while the job waits for its turn
	_play_jobs(full)
	_until(lambda: len(full.cache.store) == 30)
	assert len(_asked_of(full)) == 30
	assert set(_asked_of(full).values()) == {1}, "a message was asked twice"
	assert _ask(ids)["pending"] == []


def test_an_answer_that_comes_after_the_reply_is_kept(full, monkeypatch):
	full.delay = 0.25
	monkeypatch.setattr(ms, "BUDGET_S", 0.05)
	assert _ask(_ids(10))["pending"] == _ids(10)
	assert full.enqueued == [], "the model is reading it: no job asks it again"
	_until(lambda: full.asked)
	_until(lambda: full.cache.store)
	answer = _ask(_ids(10))
	assert [e["source"] for e in answer["list"]] == ["model"] and len(full.asked) == 1


def test_a_job_that_waits_for_its_turn_holds_nothing(full, monkeypatch):
	"""The worker is busy elsewhere: the page goes on asking, a few messages at each ask, instead of waiting for the job."""
	full.delay = 0.03
	monkeypatch.setattr(ms, "BUDGET_S", 0.07)
	ids = _ids(*range(10, 40))
	known = []
	for _ in range(3):
		known.append(len(_ask(ids)["list"]))
		full.cache.local.clear()
	assert full.enqueued and known[0] < known[1] < known[2]
	_until(lambda: len(full.cache.store) == len(full.asked))
	assert set(_asked_of(full).values()) == {1}


def test_two_jobs_on_the_same_messages_ask_once(full):
	full.delay = 0.02
	jobs = [
		threading.Thread(target=ms.finish, args=(ACCOUNT.name, "INBOX", 7, list(range(10, 20))))
		for _ in range(2)
	]
	for job in jobs:
		job.start()
	for job in jobs:
		job.join()
	assert set(_asked_of(full).values()) == {1} and len(full.asked) == 10


def test_a_job_does_not_ask_what_was_settled_while_it_waited(full, monkeypatch):
	full.delay = 0.03
	monkeypatch.setattr(ms, "BUDGET_S", 0.04)
	_ask(_ids(*range(10, 40)))
	((_args, job),) = full.enqueued
	full.cache.forward(
		ms.CACHE_S - 1
	)  # the job waited longer than its claims lasted, and others asked meanwhile
	monkeypatch.setattr(ms, "BUDGET_S", 4.0)
	_ask(_ids(*range(10, 40)))
	_until(lambda: len(full.cache.store) == 30)
	before = len(full.asked)
	full.enqueued = [(_args, job)]
	_play_jobs(full)
	assert len(full.asked) == before


def test_what_was_settled_while_the_mailbox_was_read_is_not_asked(full, monkeypatch):
	read = ms._read

	def read_while_another_settles(account, folder, validity, uids):
		messages = read(account, folder, validity, uids)
		entry = {"stream": "newsletter", "source": "model", "from": ""}
		full.cache.set_value(ms._key(account.name, folder, validity, 10), entry, expires_in_sec=ms.CACHE_S)
		return messages

	monkeypatch.setattr(ms, "_read", read_while_another_settles)
	answer = _ask(_ids(10))
	assert [e["stream"] for e in answer["list"]] == ["newsletter"] and full.asked == []
	assert not ms.Claims(ACCOUNT.name, "INBOX", 7, [10]).taken([10]), "and it is held by nobody"


def test_a_job_ends_after_the_answers_it_asked_for(full, monkeypatch):
	"""The worker's process ends with the job: an answer still on its way would be lost, and asked again."""
	full.delay = 0.1
	monkeypatch.setattr(ms, "JOB_BUDGET_S", 0.02)
	ms.finish(ACCOUNT.name, "INBOX", 7, list(range(10, 40)))
	asked = len(full.asked)
	assert asked == len(full.cache.store) == ms.WORKERS
	time.sleep(0.2)
	assert len(full.asked) == asked


def test_a_mailbox_that_fails_in_the_middle_leaves_nothing_held(full, monkeypatch):
	previews = ms._previews

	def fails(*_args):
		raise ConnectionError("the mail server went away")

	monkeypatch.setattr(ms, "_previews", fails)
	with pytest.raises(ConnectionError):
		_ask(_ids(10, 11))
	monkeypatch.setattr(ms, "_previews", previews)
	assert _ask(_ids(10, 11))["pending"] == []


def test_what_a_job_answers_in_time_is_in_the_reply_of_the_page(full, monkeypatch):
	"""NeoMail gives a message up after five replies without an answer: a reply that did not wait at all for the messages a job
	is asking would spend the five in a few seconds."""
	full.delay = 0.05
	job = threading.Thread(target=ms.finish, args=(ACCOUNT.name, "INBOX", 7, list(range(10, 18))))
	job.start()
	_until(lambda: full.asked)
	answer = _ask(_ids(*range(10, 18)))
	job.join()
	assert len(answer["list"]) == 8 and answer["pending"] == []
	assert set(_asked_of(full).values()) == {1}


def test_a_message_that_waits_is_not_read_again_from_the_mailbox(full, monkeypatch):
	full.delay = 0.3
	monkeypatch.setattr(ms, "BUDGET_S", 0.05)
	_ask(_ids(10, 11))
	full.reads.clear()
	assert sorted(_ask(_ids(10, 11))["pending"]) == sorted(_ids(10, 11))
	assert full.reads == [] and len(full.previews) == 1


def test_what_no_job_could_take_is_asked_by_the_next_ask(full, monkeypatch):
	full.delay = 0.03
	monkeypatch.setattr(ms, "BUDGET_S", 0.04)
	monkeypatch.setattr(ms, "_job_busy", lambda job_id: True)
	ids = _ids(*range(10, 40))
	_ask(ids)
	assert full.enqueued == []
	monkeypatch.setattr(ms, "BUDGET_S", 4.0)
	assert _ask(ids)["pending"] == []
	assert set(_asked_of(full).values()) == {1}


def test_what_a_dead_process_was_asking_is_asked_again_later(full, monkeypatch):
	uids = list(range(10, 40))
	assert ms.Claims(ACCOUNT.name, "INBOX", 7, uids).take(uids) == uids  # a worker takes them, then dies
	monkeypatch.setattr(ms, "BUDGET_S", 0.05)
	assert (
		_ask(_ids(*uids))["pending"] == _ids(*uids) and full.asked == []
	), "still its own, as far as anyone knows"
	full.cache.forward(ms.CLAIM_S + 1)
	monkeypatch.setattr(ms, "BUDGET_S", 4.0)
	assert _ask(_ids(*uids))["pending"] == []


def test_who_comes_back_too_late_does_not_free_the_claim_of_the_next_one(full):
	late, next_one = (ms.Claims(ACCOUNT.name, "INBOX", 7, [10]) for _ in range(2))
	late.take([10])
	full.cache.forward(ms.CLAIM_S + 1)
	assert next_one.take([10]) == [10]
	late.release(10)
	assert late.taken([10]) == {10}


def test_the_threads_that_ask_have_no_site(full, monkeypatch):
	"""nora's door of the paid calls counts a call against the person's monthly allowance where a site is bound, and a database
	connection is not shared between threads: what runs beside the request stays without frappe."""
	monkeypatch.setattr(frappe.local, "site", "site.example", raising=False)
	bound = []
	settled = ms.stream.decide

	def decide(message, ask):
		bound.append(getattr(frappe.local, "site", None))
		return settled(message, ask)

	monkeypatch.setattr(ms.stream, "decide", decide)
	assert _ask(_ids(10, 11))["pending"] == []
	assert bound == [None, None]


# ---- a model that does not answer -------------------------------------------------------------------------------------------


def test_a_model_that_does_not_answer_leaves_the_message_waiting(full):
	full.model = SILENT
	answer = _ask(_ids(1, 10))
	assert [e["id"] for e in answer["list"]] == _ids(1), "what the headers settle is said all the same"
	assert answer["pending"] == _ids(10)
	assert [v["source"] for v in full.cache.store.values()] == ["headers"], "nothing is kept of a silence"
	assert ("unavailable", 1) in full.counts


def test_a_silence_stops_the_burst(full):
	full.model = SILENT
	assert len(_ask(_ids(*range(10, 40)))["pending"]) == 30
	assert len(full.asked) <= ms.WORKERS
	assert full.enqueued == [], "a job would only ask the same silent model"


def test_nobody_asks_a_silent_model_for_a_while_then_it_is_asked_again(full):
	full.model = SILENT
	_ask(_ids(10))
	full.reads.clear()
	assert _ask(_ids(10))["pending"] == _ids(10) and len(full.asked) == 1
	assert full.reads == [], "nor is the mailbox read again for it"
	full.model = {"label": "newsletter", "probability": 0.99, "abstain": False, "source": "llm"}
	full.cache.forward(ms.REST_S + 0.1)
	answer = _ask(_ids(10))
	assert [(e["stream"], e["source"]) for e in answer["list"]] == [("newsletter", "model")]


def test_each_silence_in_a_row_makes_the_wait_longer_and_an_answer_ends_it(full):
	def rest_after_an_ask(uid):
		"""How long nobody asks after this one: the first second at which the model is asked again."""
		before = len(full.asked)
		_ask(_ids(uid))
		assert len(full.asked) == before + 1, "it was time to ask"
		seconds = 0
		while seconds < 2 * ms.REST_MAX_S:
			seconds += 1
			full.cache.forward(1)
			if not ms.Claims(ACCOUNT.name, "INBOX", 7, [uid]).resting():
				return seconds
		return None

	full.model = SILENT
	waits = [rest_after_an_ask(10) for _ in range(10)]
	assert waits[:4] == [ms.REST_S, 2 * ms.REST_S, 4 * ms.REST_S, 8 * ms.REST_S]
	assert waits == sorted(waits) and waits[-1] == waits[-2] == ms.REST_MAX_S
	full.model = {"label": "person", "probability": 0.99, "abstain": False, "source": "llm"}
	assert _ask(_ids(11))["pending"] == []
	full.model = SILENT
	assert rest_after_an_ask(12) == ms.REST_S


def test_a_job_that_meets_a_silent_model_ends_and_holds_nothing(full):
	full.model = SILENT
	ms.finish(ACCOUNT.name, "INBOX", 7, list(range(10, 40)))
	assert len(full.asked) <= ms.WORKERS and full.cache.store == {}
	full.cache.forward(ms.REST_S + 0.1)
	full.model = {"label": "person", "probability": 0.99, "abstain": False, "source": "llm"}
	assert _ask(_ids(*range(10, 40)))["pending"] == []


def test_the_phone_keeps_a_readable_list_beside_a_silent_model_and_does_not_make_it_ask(request):
	site = request.getfixturevalue("phone")
	site.model = SILENT
	for _ in range(30):  # how many times the phone asks, four seconds apart
		site.cache.local.clear()
		answer = ms.get_streams(ACCOUNT.name, "INBOX", "[1, 2, 3]")
		assert answer == {
			"enabled": True,
			"streams": {"1": "newsletter", "2": "notification"},
			"pending": [3],
		}
		site.cache.forward(4)
	assert len(site.asked) <= 6, "thirty asks of the phone within two minutes, six of the model at most"


def test_the_persons_choice_is_said_of_a_message_that_waits(request):
	site = request.getfixturevalue("corrections")
	site.model = SILENT
	three = _ids(3)[0]
	assert _ask([three])["pending"] == [three]
	_correct((three, "newsletter"), sender=True)
	entry = _ask([three])
	assert entry["pending"] == [] and entry["list"][0]["stream"] == "newsletter"


def test_what_is_kept_of_a_message_that_waits_is_never_a_word_of_it(full):
	full.model = SILENT
	_ask(_ids(10))
	names = [name.decode() for name in full.cache.raw]
	assert names and all(name.startswith("site|neomail_stream:") for name in names), "kept by a clear-cache"
	text = " ".join(names) + " ".join(str(value) for value in full.cache.raw.values())
	assert "person10" not in text and "exemple" not in text and "devis" not in text


# ---- what the box answers, told apart ------------------------------------------------------------------------------------------


@pytest.fixture
def nora(monkeypatch):
	"""nora's client of the box, replaced: the app's own CI does not install nora."""
	client = SimpleNamespace(reply={}, _endpoint=lambda: ("https://box.example/decide", "key"))
	client._post = lambda url, key, task, text, timeout: client.reply
	monkeypatch.setitem(sys.modules, "nora", SimpleNamespace(api=SimpleNamespace(decide=client)))
	monkeypatch.setitem(sys.modules, "nora.api", SimpleNamespace(decide=client))
	monkeypatch.setitem(sys.modules, "nora.api.decide", client)
	return client


@pytest.mark.parametrize("error", [503, 502, 504, 500, 429, 401, "unreachable"])
def test_a_box_that_is_busy_or_away_gave_no_answer(nora, error):
	nora.reply = {"_error": error}
	assert READER()("From: x") is None


@pytest.mark.parametrize("error", [400, 413, 422, "label"])
def test_a_text_the_box_refuses_is_a_persons_for_a_short_while_and_stops_nobody(
	nora, full, monkeypatch, error
):
	"""Asked again and again, a text the box never takes would keep the whole mailbox waiting behind it."""
	nora.reply = {"_error": error}
	refused = READER()("From: x")
	assert refused is not None
	full.model = refused
	answer = _ask(_ids(10, 11))
	assert [(e["stream"], e["source"]) for e in answer["list"]] == [("person", "default")] * 2
	assert set(full.cache.ttl.values()) == {ms.DEFAULT_CACHE_S}
	assert not ms.Claims(ACCOUNT.name, "INBOX", 7, []).resting()
