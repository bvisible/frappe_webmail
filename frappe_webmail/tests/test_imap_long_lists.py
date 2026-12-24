# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""A long list of messages goes to the mail server in commands it accepts.

imapclient writes every number of a list, separated by commas: past some 800 messages with numbers of four digits, the
server refused the command (« Argument exceeds maximum length of 4096 bytes »), and what asked for it started over
without end. The numbers that follow each other are written as a range, and what is still too long goes in several
commands, except a move and a copy: cut in two, the second one failing would leave half of it done.

A small IMAP server on this machine answers over a real connection, and refuses what ours refuses: the client is the one
the app builds, with the imapclient installed (3 on Frappe 15, 4 on Frappe 16).

Run with:
    bench --site prodclone.local run-tests --app frappe_webmail --module frappe_webmail.tests.test_imap_long_lists
"""

import re
import socket
import threading
import unittest

from imapclient.exceptions import IMAPClientError

from frappe_webmail import webmail_api
from frappe_webmail.utils import imap_client

# What our mail server says of a longer argument
LONGEST_ARGUMENT = 4096
COMMAND = re.compile(r"UID (FETCH|STORE|SEARCH|MOVE|COPY|EXPUNGE)(?: UID)? ([0-9:,]+)(.*)")


def _numbers(asked):
	"""The numbers a set of messages names, as a server reads it."""
	named = set()
	for part in asked.split(","):
		first, _sep, last = part.partition(":")
		named.update(range(int(first), int(last or first) + 1))
	return named


class _Server:
	"""One folder of numbered messages, their flags, and the commands it was given. `refuses`: the rank of the STORE it
	says no to."""

	def __init__(self, uids):
		self.flags = {uid: set() for uid in uids}
		self.moved, self.copied = set(), set()
		self.refuses = None
		self.lines = []
		self.connection = None
		self.listener = socket.create_server(("127.0.0.1", 0))
		self.port = self.listener.getsockname()[1]
		threading.Thread(target=self._serve, daemon=True).start()

	def sent(self, name):
		return [line for line in self.lines if line.startswith(f"UID {name} ")]

	def _serve(self):
		can = b"IMAP4rev1 UIDPLUS MOVE"
		try:
			self.connection, _address = self.listener.accept()
			self.connection.sendall(b"* OK [CAPABILITY %s] ready\r\n" % can)
			for line in self.connection.makefile("rb"):
				tag, _sep, command = line.decode().strip().partition(" ")
				self.lines.append(command)
				said = "OK done"
				if "CAPABILITY" in command:
					self.connection.sendall(b"* CAPABILITY %s\r\n" % can)
				elif command.upper().startswith("SELECT"):
					self.connection.sendall(b"* %d EXISTS\r\n" % len(self.flags))
				elif command.startswith("UID "):
					said = self._numbered(command)
				self.connection.sendall(f"{tag} {said}\r\n".encode())
		except OSError:
			return

	def _numbered(self, command):
		if max(len(word) for word in command.split(" ")) > LONGEST_ARGUMENT:
			return f"BAD [PARSE] Argument exceeds maximum length of {LONGEST_ARGUMENT} bytes."
		name, asked, rest = COMMAND.fullmatch(command).groups()
		uids = sorted(_numbers(asked) & set(self.flags))
		if name == "STORE" and len(self.sent("STORE")) == self.refuses:
			return "NO not now"
		out = []
		if name == "FETCH":
			# What another client did meanwhile, told without its UID: it is no answer to what was asked
			out.append("* 2 FETCH (FLAGS (\\Flagged))")
			out += [f"* {uid} FETCH (UID {uid} RFC822.SIZE {uid * 10})" for uid in uids]
		elif name == "STORE":
			for uid in uids:
				marks = set(re.search(r"\((.*)\)", rest).group(1).split())
				self.flags[uid] = self.flags[uid] - marks if "-FLAGS" in rest else self.flags[uid] | marks
				if ".SILENT" not in rest:
					out.append(f"* {uid} FETCH (UID {uid} FLAGS ({' '.join(sorted(self.flags[uid]))}))")
		elif name == "SEARCH":
			found = [uid for uid in uids if "UNSEEN" not in rest or "\\Seen" not in self.flags[uid]]
			out.append(f"* SEARCH {' '.join(map(str, found))}")
		elif name == "COPY":
			self.copied.update(uids)
		else:
			gone = [uid for uid in uids if name == "MOVE" or "\\Deleted" in self.flags[uid]]
			self.moved.update(gone if name == "MOVE" else ())
			for uid in gone:
				del self.flags[uid]
		self.connection.sendall("".join(f"{line}\r\n" for line in out).encode())
		return "OK done"

	def close(self):
		for sock in (self.connection, self.listener):
			if sock is not None:
				sock.close()


class TestALongListOfMessages(unittest.TestCase):
	def _folder(self, uids):
		self.server = _Server(uids)
		self.addCleanup(self.server.close)
		client = imap_client.IMAPClient(
			host="127.0.0.1", port=self.server.port, ssl=False, timeout=imap_client.imap_timeout()
		)
		client.login("user", "secret")
		client.select_folder("INBOX")
		return client

	def assertShort(self, name, least=2):
		"""Several commands, each one a line any server takes."""
		sent = self.server.sent(name)
		self.assertGreaterEqual(len(sent), least)
		self.assertLessEqual(max(map(len, sent)), 1000)

	def test_a_thousand_messages_that_follow_each_other_are_one_short_command(self):
		client = self._folder(range(1000, 2500))
		got = client.fetch(list(range(1000, 2000)), ["RFC822.SIZE"])
		self.assertEqual({uid: data[b"RFC822.SIZE"] for uid, data in got.items()}, _sizes(range(1000, 2000)))
		self.assertEqual(self.server.sent("FETCH"), ["UID FETCH 1000:1999 (RFC822.SIZE)"])

	def test_scattered_messages_are_read_in_short_commands_and_no_other_is(self):
		client = self._folder(range(1, 9000))
		asked = list(range(1001, 9000, 3))
		got = client.fetch(asked, ["RFC822.SIZE"])
		self.assertEqual({uid: data[b"RFC822.SIZE"] for uid, data in got.items()}, _sizes(asked))
		self.assertShort("FETCH", least=10)
		named = [uid for line in self.server.sent("FETCH") for uid in _numbers(line.split(" ")[2])]
		self.assertEqual(sorted(named), asked, "each message asked for once, and none beside them")

	def test_numbers_in_any_order_written_as_text_and_twice_are_read_once_each(self):
		client = self._folder(range(1, 9000))
		asked = [str(uid) for uid in range(8999, 1000, -2)]
		self.assertEqual(set(client.fetch(asked + asked, ["RFC822.SIZE"])), {int(uid) for uid in asked})
		self.assertShort("FETCH")

	def test_a_message_gone_since_leaves_the_others(self):
		client = self._folder([uid for uid in range(1000, 2000) if uid != 1500])
		got = client.fetch(list(range(1000, 2000)), ["RFC822.SIZE"])
		self.assertEqual(set(got), set(range(1000, 2000)) - {1500})

	def test_a_list_that_holds_in_one_command_goes_as_it_did(self):
		client = self._folder(range(1, 200))
		self.assertEqual(set(client.fetch([3, 4, 5, 9], ["RFC822.SIZE"])), {3, 4, 5, 9} | self._stock_extra())
		client.add_flags([3, 4, 5], [b"\\Seen"])
		client.move([3, 4, 5], "Archive")
		self.assertEqual(
			[line for line in self.server.lines if line.startswith("UID ")],
			[
				"UID FETCH 3,4,5,9 (RFC822.SIZE)",
				"UID STORE 3,4,5 +FLAGS (\\Seen)",
				'UID MOVE 3,4,5 "Archive"',
			],
		)

	def _stock_extra(self):
		"""imapclient 3 hands back what another client did meanwhile too; 4 does not."""
		import imapclient

		return {2} if imapclient.version_info[0] < 4 else set()

	def test_a_search_among_many_messages_finds_them_all(self):
		client = self._folder(range(1, 9000))
		asked = list(range(1001, 9000, 3))
		client.add_flags(asked[:100], [b"\\Seen"])
		text = ",".join(map(str, asked))
		self.assertEqual(sorted(client.search(["UID", text])), asked)
		self.assertEqual(sorted(client.search(["UID", text, "UNSEEN"])), asked[100:])
		self.assertShort("SEARCH")

	def test_many_messages_are_marked_and_unmarked(self):
		client = self._folder(range(1, 9000))
		asked = set(range(1001, 9000, 3))
		client.add_flags(list(asked), [b"\\Seen", b"\\Flagged"])
		self.assertEqual({uid for uid, flags in self.server.flags.items() if "\\Seen" in flags}, asked)
		client.remove_flags(list(asked), [b"\\Seen"])
		self.assertEqual({frozenset(self.server.flags[uid]) for uid in asked}, {frozenset({"\\Flagged"})})
		self.assertShort("STORE")

	def test_a_mark_that_stops_halfway_says_so_and_asked_again_it_is_whole(self):
		client = self._folder(range(1, 9000))
		asked = list(range(1001, 9000, 3))
		self.server.refuses = 2
		with self.assertRaises(IMAPClientError):
			client.add_flags(asked, [b"\\Seen"])
		self.assertEqual(len(self.server.sent("STORE")), 2, "nothing is sent after the refusal")
		client.add_flags(asked, [b"\\Seen"])
		self.assertEqual({uid for uid, flags in self.server.flags.items() if "\\Seen" in flags}, set(asked))

	def test_many_messages_are_deleted_and_the_ones_marked_by_others_stay(self):
		client = self._folder(range(1, 9000))
		self.server.flags[1002].add("\\Deleted")
		asked = set(range(1001, 9000, 3))
		webmail_api._remove_from_folder(client, list(asked))
		self.assertEqual(set(self.server.flags), set(range(1, 9000)) - asked)
		self.assertShort("EXPUNGE")

	def test_many_messages_move_and_are_copied_in_one_command(self):
		client = self._folder(range(1000, 3000))
		client.copy(list(range(1000, 2000)), "Archive")
		client.move(list(range(1000, 2000)), "Archive")
		self.assertEqual((self.server.copied, self.server.moved), (set(range(1000, 2000)),) * 2)
		sent = self.server.sent("COPY") + self.server.sent("MOVE")
		self.assertEqual(sent, ['UID COPY 1000:1999 "Archive"', 'UID MOVE 1000:1999 "Archive"'])

	def test_a_move_too_long_for_the_server_is_refused_whole_never_half_done(self):
		client = self._folder(range(1, 9000))
		for act, done in ((client.move, self.server.moved), (client.copy, self.server.copied)):
			with self.assertRaises(IMAPClientError):
				act(list(range(1001, 9000, 3)), "Archive")
			self.assertEqual(done, set())
		self.assertEqual((len(self.server.sent("MOVE")), len(self.server.sent("COPY"))), (1, 1))


def _sizes(uids):
	return {uid: uid * 10 for uid in uids}
