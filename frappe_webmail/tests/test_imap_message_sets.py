# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""A set of messages written as IMAP writes one (`1:*`) is read, whatever the version of imapclient.

imapclient 4 sends the command, then reads the messages asked for as numbers, to keep their answers only: `1:*` raised
ValueError. The app asks for a set where it can't name the messages: what changed in a folder since its last look
(mailcraft_changes), and what arrived in a folder since a move (mailcraft_jmap, neomail_snooze).

A small IMAP server on this machine answers, over a real connection: the client is the one the app builds.

Run with:
    bench --site prodclone.local run-tests --app frappe_webmail --module frappe_webmail.tests.test_imap_message_sets
"""

import socket
import threading
import unittest
from unittest.mock import patch

from frappe_webmail import mailcraft_jmap
from frappe_webmail.utils import imap_client

MESSAGES = {3: ("\\Seen", b"<three@webmail.test>"), 7: ("", b"<seven@webmail.test>")}


def _answers(command):
	"""The FETCH answers of the server's folder for this command line, as a server writes them."""
	out = b""
	for number, (uid, (flags, message_id)) in enumerate(MESSAGES.items(), 1):
		if b"HEADER.FIELDS" in command:
			field = b"Message-ID: " + message_id + b"\r\n\r\n"
			out += b"* %d FETCH (UID %d BODY[HEADER.FIELDS (MESSAGE-ID)] {%d}\r\n" % (number, uid, len(field))
			out += field + b")\r\n"
		else:
			out += b"* %d FETCH (UID %d FLAGS (%s))\r\n" % (number, uid, flags.encode())
	return out


class _Server:
	"""It greets, says yes to every command, and answers a FETCH with the messages of its folder; it keeps the lines."""

	def __init__(self):
		self.listener = socket.create_server(("127.0.0.1", 0))
		self.port = self.listener.getsockname()[1]
		self.lines = []
		self.connection = None
		threading.Thread(target=self._serve, daemon=True).start()

	def _serve(self):
		try:
			self.connection, _address = self.listener.accept()
			self.connection.sendall(b"* OK [CAPABILITY IMAP4rev1 CONDSTORE] ready\r\n")
			for line in self.connection.makefile("rb"):
				tag, _sep, command = line.strip().partition(b" ")
				self.lines.append(command.decode())
				if b"CAPABILITY" in command:
					self.connection.sendall(b"* CAPABILITY IMAP4rev1 CONDSTORE\r\n")
				if command.upper().startswith(b"SELECT"):
					self.connection.sendall(b"* %d EXISTS\r\n* OK [UIDVALIDITY 1] ok\r\n" % len(MESSAGES))
				if command.upper().startswith(b"UID FETCH"):
					self.connection.sendall(_answers(command))
				self.connection.sendall(tag + b" OK done\r\n")
		except OSError:
			return

	def close(self):
		for sock in (self.connection, self.listener):
			if sock is not None:
				sock.close()


class TestAMessageSetIsRead(unittest.TestCase):
	def setUp(self):
		self.server = _Server()
		self.addCleanup(self.server.close)
		self.client = imap_client.IMAPClient(
			host="127.0.0.1", port=self.server.port, ssl=False, timeout=imap_client.imap_timeout()
		)
		self.client.login("user", "secret")
		self.client.select_folder("INBOX")

	def test_every_message_the_server_answers_for_is_there(self):
		got = self.client.fetch("1:*", ["FLAGS"])
		self.assertEqual({uid: data[b"FLAGS"] for uid, data in got.items()}, {3: (b"\\Seen",), 7: ()})
		self.assertEqual(self.server.lines[-1], "UID FETCH 1:* (FLAGS)")

	def test_what_changed_since_a_state_is_asked_with_its_modifier(self):
		got = self.client.fetch("1:*", ["FLAGS"], modifiers=["CHANGEDSINCE 12"])
		self.assertEqual(set(got), {3, 7})
		self.assertEqual(self.server.lines[-1], "UID FETCH 1:* (FLAGS) (CHANGEDSINCE 12)")

	def test_what_arrived_in_a_folder_is_told_by_its_message_id(self):
		self.assertEqual(
			mailcraft_jmap._message_ids(self.client, "3:*"),
			{3: b"<three@webmail.test>", 7: b"<seven@webmail.test>"},
		)

	def test_messages_named_one_by_one_are_left_to_imapclient(self):
		with patch.object(imap_client._IMAPClient, "fetch", return_value="imapclient's") as stock:
			for named in ([3, 7], [3], 3, "3", b"7", (3, 7)):
				self.assertEqual(self.client.fetch(named, ["FLAGS"]), "imapclient's", named)
			self.assertEqual(stock.call_count, 6)
			# A set never goes to imapclient, whose version 4 refuses it after the server answered.
			for asked in ("1:*", b"3:*", "3,7", "3:5,7"):
				self.assertEqual(set(self.client.fetch(asked, ["FLAGS"])), {3, 7}, asked)
			self.assertEqual(stock.call_count, 6)
