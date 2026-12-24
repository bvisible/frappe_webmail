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
from itertools import pairwise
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
	return base


def _play_jobs(site):
	"""Run what was queued, as the worker does: one after the other, each a process of its own."""
	jobs, site.enqueued = site.enqueued, []
	for _args, kwargs in jobs:
		site.cache.local.clear()
		ms.finish(**{k: kwargs[k] for k in kwargs if k not in ("queue", "timeout", "job_id", "deduplicate")})


def _owe(*uids):
	ms.Line(ACCOUNT.name).leave("INBOX", 7, uids)


def _until(condition, seconds=3.0):
	end = time.monotonic() + seconds
	while not condition() and time.monotonic() < end:
		time.sleep(0.01)
	assert condition()


def _asked_of(site):
	"""{sender: how many times the model was asked about their message}"""
	return Counter(text.split("<", 1)[1].split(">", 1)[0] for text in site.asked)


def _minute(site):
	"""A minute goes by: the app's minute hand looks, and the worker plays what it queued."""
	site.cache.forward(60)
	site.cache.local.clear()
	ms.tick()
	_play_jobs(site)


SURE = {"label": "person", "probability": 0.99, "abstain": False, "source": "llm"}


def _busy_box(answers_one_in):
	"""A box that serves other people first: it answers one ask in so many, and gives nothing to the others."""
	turns, lock = [0], threading.Lock()

	def model(_text):
		with lock:
			turns[0] += 1
			return SURE if turns[0] % answers_one_in == 0 else SILENT

	return model


# ---- a mailbox is finished without anybody looking ------------------------------------------------------------------------


@pytest.mark.parametrize("answers_one_in", [1, 2, 6])
def test_a_mailbox_is_finished_after_the_page_is_closed(full, monkeypatch, answers_one_in):
	full.model = _busy_box(answers_one_in)
	monkeypatch.setattr(ms, "BUDGET_S", 0.0)
	assert len(_ask(_ids(*range(10, 40)))["pending"]) == 30  # one ask, then the page is closed
	_play_jobs(full)
	for _ in range(600):  # the longest rest is five minutes
		if len(full.cache.store) == 30:
			break
		_minute(full)
	assert len(full.cache.store) == 30
	assert len(full.asked) <= 30 * answers_one_in, "one ask for each message, and one for each silence"


def test_a_job_whose_time_is_up_queues_the_next_one_behind_the_others(full, monkeypatch):
	"""A short turn, then the queue's other jobs, then the next turn: the mailbox does not keep the worker, and does not wait for
	the minute hand, which is late where the default queue is long."""
	full.delay = 0.02
	monkeypatch.setattr(ms, "JOB_BUDGET_S", 0.05)
	_owe(*range(10, 40))
	turns = []
	ms.finish(ACCOUNT.name)
	while full.enqueued:
		((_args, job),) = full.enqueued  # one at a time
		turns.append(job["job_id"])
		_play_jobs(full)
	assert len(full.cache.store) == 30 and set(_asked_of(full).values()) == {1}
	assert (
		len(turns) >= 2 and len(set(turns)) == 2
	), "two names in turn: a job still runs when it queues the next"
	assert all(one != other for one, other in pairwise(turns))


@pytest.mark.parametrize("waits_or_runs", [0, 1])
def test_a_page_queues_nothing_beside_a_job_of_the_mailbox(full, monkeypatch, waits_or_runs):
	monkeypatch.setattr(ms, "BUDGET_S", 0.0)
	full.busy.add(f"{ms.Line(ACCOUNT.name).job_id}:{waits_or_runs}")
	assert _ask(_ids(*range(10, 40)))["pending"]
	assert full.enqueued == []
	full.busy.clear()
	assert _ask(_ids(*range(10, 40)))["pending"]
	assert len(full.enqueued) == 1


def test_a_box_silent_for_long_is_left_to_the_minute_hand_and_gives_the_worker_back(full, monkeypatch):
	slept = []
	monkeypatch.setattr(ms, "_pause", lambda seconds: (slept.append(seconds), full.cache.forward(seconds)))
	full.model = SILENT
	_owe(*range(10, 40))
	ms.finish(ACCOUNT.name)
	assert full.enqueued == [] and ms.Line(ACCOUNT.name).resting() > ms.LONG_REST_S
	assert slept and max(slept) <= ms.LONG_REST_S


def test_nobody_is_queued_when_nothing_is_owed(full):
	_ask(_ids(10, 11))
	full.enqueued.clear()
	for _ in range(3):
		full.cache.forward(60)
		ms.tick()
	assert full.enqueued == []


def test_the_minute_queues_one_job_for_a_mailbox(full):
	full.model = SILENT
	_ask(_ids(*range(10, 40)))
	ms.tick()
	assert full.enqueued == [], "not while the box is left alone"
	full.cache.forward(60)
	ms.tick()
	((_args, job),) = full.enqueued
	assert job["account_name"] == ACCOUNT.name and job["deduplicate"] is True and job["queue"] == "short"
	assert set(job) == {
		"account_name",
		"turn",
		"queue",
		"timeout",
		"job_id",
		"deduplicate",
	}, "never a message"


def test_the_minute_does_nothing_where_the_tabs_are_off(full, monkeypatch):
	full.model = SILENT
	_ask(_ids(10))
	full.cache.forward(60)
	monkeypatch.setattr(ms, "enabled", lambda: False)
	ms.tick()
	assert full.enqueued == []


def test_the_apps_minute_hand_looks_after_the_tabs_whatever_happens_to_them(monkeypatch):
	from frappe_webmail import neomail_snooze

	seen = []
	monkeypatch.setattr(neomail_snooze, "ready", lambda: seen.append("snooze"))
	monkeypatch.setattr(ms, "tick", lambda: seen.append("tabs"))
	neomail_snooze.tick()
	assert sorted(seen) == ["snooze", "tabs"]

	def broken():
		raise RuntimeError("no Redis")

	monkeypatch.setattr(ms, "tick", broken)
	monkeypatch.setattr(frappe, "log_error", lambda *a, **k: seen.append("logged"))
	neomail_snooze.tick()
	assert seen[-2:] == ["logged", "snooze"], "a message put away comes back all the same"


def test_the_first_answer_ends_the_rest(full):
	line = ms.Line(ACCOUNT.name)
	for _ in range(5):
		line.silent()
		full.cache.forward(line.resting())
	line.silent()
	assert line.resting() > ms.LONG_REST_S
	line.answered()  # an ask that was on its way: the box serves again
	assert line.resting() == 0
	line.silent()
	assert line.resting() <= ms.REST_S


def test_a_job_waits_a_short_silence_out_and_leaves_a_long_one_to_the_minute(full, monkeypatch):
	_owe(*range(10, 40))
	full.model = _busy_box(2)  # never more than three silences in a row, in whatever order the three asks end
	ms.finish(ACCOUNT.name)
	assert len(full.cache.store) == 30, "an answer now and then is enough to go on"
	assert len(full.reads) == 1, "and what got no answer is asked again without reading the mailbox again"
	full.cache.delete(*list(full.cache.raw))
	full.asked.clear()
	full.model = SILENT
	_ask(_ids(*range(10, 40)))
	ms.finish(ACCOUNT.name)
	assert len(full.asked) <= 8 * ms.WORKERS, "a box that never answers ends the job"
	assert not ms.Line(ACCOUNT.name).busy()


def test_a_mailbox_closed_meanwhile_is_forgotten(full, monkeypatch):
	full.model = SILENT
	_ask(_ids(10))
	full.cache.forward(60)
	monkeypatch.setattr(ms, "_as_owner", lambda account_name: None)
	ms.tick()
	_play_jobs(full)
	ms.tick()
	assert full.enqueued == []


def test_a_mailbox_that_cannot_be_read_is_said_once_and_not_tried_every_minute(full, monkeypatch):
	full.model = SILENT
	_ask(_ids(10))
	full.cache.forward(60)

	def refused(*_args):
		raise ConnectionError("the password was changed")

	monkeypatch.setattr(ms, "_read", refused)
	ms.tick()
	with pytest.raises(ConnectionError):
		_play_jobs(full)
	assert not ms.Line(ACCOUNT.name).busy()
	ms.tick()
	assert full.enqueued == []


@pytest.mark.parametrize("folder_gone", [True, False])
def test_messages_that_are_gone_are_no_longer_owed(full, folder_gone):
	full.model = SILENT
	_ask(_ids(10, 11))
	full.cache.forward(60)
	full.model, full.gone = SURE, folder_gone
	if not folder_gone:
		full.messages.pop(10)
	ms.finish(ACCOUNT.name)
	full.enqueued.clear()
	ms.tick()
	assert full.enqueued == [] and len(full.cache.store) == (0 if folder_gone else 1)
	assert _ask(_ids(10))["notFound"] == _ids(10)


def test_what_a_mailbox_is_owed_has_a_limit_and_the_newest_come_first(full, monkeypatch):
	full.model = SILENT
	monkeypatch.setattr(ms, "MAX_OWED", 5)
	_ask(_ids(*range(10, 40)))
	assert [uid for _folder, _validity, uid in ms.Line(ACCOUNT.name).owed(10)] == [39, 38, 37, 36, 35]


# ---- one line for a mailbox -------------------------------------------------------------------------------------------------


def test_a_mailbox_never_has_more_than_three_asks_at_once(full, monkeypatch):
	"""The box takes three at a time for the whole class: a fourth only waits in line, and is refused."""
	full.delay, said = 0.02, []
	monkeypatch.setattr(
		ms, "_prefs", lambda user, account_name: {}
	)  # these threads are requests without a site
	_owe(*range(10, 40))

	def page():
		said.append(len(ms.stream_get({"accountId": "Aaaa", "ids": _ids(*range(10, 40))})["list"]))

	people = [threading.Thread(target=someone) for someone in (page, lambda: ms.finish(ACCOUNT.name), page)]
	for someone in people:
		someone.start()
	for someone in people:
		someone.join()
	assert said == [30, 30] and len(full.cache.store) == 30
	assert full.most_at_once <= 3 == ms.WORKERS
	assert set(_asked_of(full).values()) == {1}


def test_what_ends_after_the_reply_still_holds_the_line(full, monkeypatch):
	full.delay = 0.2
	monkeypatch.setattr(ms, "BUDGET_S", 0.05)
	_ask(_ids(*range(10, 20)))
	_ask(
		_ids(*range(20, 30))
	)  # another window of the same mailbox, while the first three are still being read
	assert full.most_at_once <= 3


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
	_until(lambda: full.cache.store)
	_play_jobs(full)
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
	_owe(*range(10, 20))
	jobs = [threading.Thread(target=ms.finish, args=(ACCOUNT.name,)) for _ in range(2)]
	for job in jobs:
		job.start()
	for job in jobs:
		job.join()
	assert set(_asked_of(full).values()) == {1} and len(full.asked) == 10


def test_a_job_does_not_ask_what_was_settled_while_it_waited(full, monkeypatch):
	monkeypatch.setattr(ms, "BUDGET_S", 0.0)
	_ask(_ids(*range(10, 40)))
	monkeypatch.setattr(ms, "BUDGET_S", 4.0)
	assert _ask(_ids(*range(10, 40)))["pending"] == []
	_play_jobs(full)
	assert len(full.asked) == 30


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
	assert not ms.Line(ACCOUNT.name).busy(), "and the line is given up"


def test_a_job_ends_after_the_answers_it_asked_for(full, monkeypatch):
	"""The worker's process ends with the job: an answer still on its way would be lost, and asked again."""
	full.delay = 0.1
	monkeypatch.setattr(ms, "JOB_BUDGET_S", 0.05)
	_owe(*range(10, 40))
	ms.finish(ACCOUNT.name)
	asked = len(full.asked)
	assert asked == len(full.cache.store) == ms.WORKERS
	time.sleep(0.2)
	assert len(full.asked) == asked
	assert len(ms.Line(ACCOUNT.name).owed(100)) == 30 - ms.WORKERS


def test_a_mailbox_that_fails_in_the_middle_leaves_nothing_held(full, monkeypatch):
	previews = ms._previews

	def fails(*_args):
		raise ConnectionError("the mail server went away")

	monkeypatch.setattr(ms, "_previews", fails)
	with pytest.raises(ConnectionError):
		_ask(_ids(10, 11))
	monkeypatch.setattr(ms, "_previews", previews)
	assert _ask(_ids(10, 11))["pending"] == []


def test_what_a_job_answers_in_time_is_in_the_reply_of_the_page(full):
	"""NeoMail gives a message up after five replies without an answer: a reply that did not wait at all for the messages a job
	is asking would spend the five in a few seconds."""
	full.delay = 0.05
	_owe(*range(10, 18))
	job = threading.Thread(target=ms.finish, args=(ACCOUNT.name,))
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


def test_a_window_larger_than_one_reading_is_settled_all_the_same(full, monkeypatch):
	monkeypatch.setattr(ms, "BATCH", 8)
	pending = _ask(_ids(*range(10, 40)))["pending"]
	assert len(pending) == 22 and full.previews == [list(range(39, 31, -1))], "the newest first"
	_play_jobs(full)
	assert _ask(_ids(*range(10, 40)))["pending"] == []
	assert set(_asked_of(full).values()) == {1}


def test_what_a_dead_process_was_asking_is_asked_again_later(full, monkeypatch):
	uids = list(range(10, 40))
	assert ms.Line(ACCOUNT.name).take()  # a worker takes the line, then dies
	monkeypatch.setattr(ms, "BUDGET_S", 0.05)
	answer = _ask(_ids(*uids))
	assert answer["pending"] == _ids(*uids) and full.asked == [], "still its own, as far as anyone knows"
	full.cache.forward(ms.LINE_S + 1)
	monkeypatch.setattr(ms, "BUDGET_S", 4.0)
	assert _ask(_ids(*uids))["pending"] == []


def test_who_comes_back_too_late_does_not_free_the_line_of_the_next_one(full):
	late, next_one = ms.Line(ACCOUNT.name), ms.Line(ACCOUNT.name)
	assert late.take() and not next_one.take()
	full.cache.forward(ms.LINE_S + 1)
	assert next_one.take()
	late.release()
	assert late.busy()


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
			if not ms.Line(ACCOUNT.name).resting():
				return seconds
		return None

	full.model = SILENT
	waits = [rest_after_an_ask(10) for _ in range(10)]
	assert waits[:4] == [ms.REST_S, 2 * ms.REST_S, 4 * ms.REST_S, 8 * ms.REST_S]
	assert waits == sorted(waits) and waits[-1] == waits[-2] == ms.REST_MAX_S
	full.model = SURE
	assert _ask(_ids(11))["pending"] == []
	full.model = SILENT
	assert rest_after_an_ask(12) == ms.REST_S


def test_a_job_that_meets_a_silent_model_ends_and_holds_nothing(full):
	full.model = SILENT
	_owe(*range(10, 40))
	ms.finish(ACCOUNT.name)
	assert len(full.asked) <= 8 * ms.WORKERS and full.cache.store == {}
	full.cache.forward(ms.REST_MAX_S)
	full.model = SURE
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
	client.waited = []

	def post(url, key, task, text, timeout):
		client.waited.append(timeout)
		return client.reply

	client._post = post
	monkeypatch.setitem(sys.modules, "nora", SimpleNamespace(api=SimpleNamespace(decide=client)))
	monkeypatch.setitem(sys.modules, "nora.api", SimpleNamespace(decide=client))
	monkeypatch.setitem(sys.modules, "nora.api.decide", client)
	return client


@pytest.mark.parametrize("error", [503, 502, 504, 500, 429, 401, "unreachable"])
def test_a_box_that_is_busy_or_away_gave_no_answer(nora, error):
	nora.reply = {"_error": error}
	assert READER(1.0)("From: x") is None


def test_an_ask_of_a_job_listens_longer_than_an_ask_of_the_page(nora, full, monkeypatch):
	"""The box works on a mail for as long as it takes, whether somebody still listens or not: a job, which nobody waits for, hears
	the answers that come after the four seconds of a page."""
	nora.reply = SURE
	monkeypatch.setattr(ms, "_model", READER)
	_ask(_ids(10))
	assert nora.waited == [ms.BUDGET_S]
	_owe(11)
	ms.finish(ACCOUNT.name)
	assert nora.waited == [ms.BUDGET_S, ms.ASK_S] and ms.ASK_S > ms.BUDGET_S
	longest_job = (
		2 * ms.BUDGET_S + ms.JOB_BUDGET_S + ms.ASK_S
	)  # waits for the line, asks, hears the last answers
	assert longest_job < ms.JOB_TIMEOUT_S < ms.LINE_S


@pytest.mark.parametrize("error", [400, 413, 422, "label"])
def test_a_text_the_box_refuses_is_a_persons_for_a_short_while_and_stops_nobody(
	nora, full, monkeypatch, error
):
	"""Asked again and again, a text the box never takes would keep the whole mailbox waiting behind it."""
	nora.reply = {"_error": error}
	refused = READER(1.0)("From: x")
	assert refused is not None
	full.model = refused
	answer = _ask(_ids(10, 11))
	assert [(e["stream"], e["source"]) for e in answer["list"]] == [("person", "default")] * 2
	assert set(full.cache.ttl.values()) == {ms.DEFAULT_CACHE_S}
	assert not ms.Line(ACCOUNT.name).resting()
