# Copyright (c) 2026, Neoservice and contributors
# For license information, please see license.txt

"""The webmail's one door into the Neoffice Drive (the `suite` app, from 0.1.0): the folders a person may file into,
putting the bytes of an attachment in one of them, and reading a file back.

suite 0.1.0 keeps the Drive as nodes (`Drive Node`: a root, a folder, a file), each root with its quota, and answers for
the rights itself. Everything of this app that files, lists or reads a byte of the Drive goes through this module, and
through nothing else:

- what suite publishes (`from suite import drive`) is called as it is: `ensure_folder`, `store_file`, `read_file`,
  `check`, `node_url`, `personal_root_for`, `ensure_personal_root`. `store_file` keeps the bytes once whatever their
  names, gives the title out free in the folder, and charges the quota of the root; nothing is repeated here;
- what suite keeps private (listing a folder, the search, the shared folders, one node's row, the Craft editors) is
  imported in `_core()` and nowhere else, so that a change of the upstream is one line here;
- `contract_problems()` says where the upstream no longer matches what this module calls. The test of this module runs
  it: it turns red, on a site that has suite, when a merge of the upstream changes a name or a parameter.

Nothing of suite is changed for this: no line is added to the fork. The Drive acts for the session's person (the
webmail always runs as the person who asks), and decides what they may see, file into or read: a node the person may
not read is a node that is not there.

Where suite is not installed, or is not the Drive of 0.1.0, `available()` is false and nothing here must be called.
Run on a site with suite (the clone of osiris): the app's own CI installs no suite and skips the Drive's tests.
"""

import inspect
import io
import os
from importlib import import_module

import frappe
from frappe import _

# How deep a search result's path is spelled out (« Mon Drive / Clients / … »)
PATH_DEPTH = 6
# The longest title a file or a folder gets from this app: the Drive's titles hold 140 characters, and a taken one is
# numbered by the Drive (« Facture (2).pdf »), which needs room
MAX_NAME = 130
# The longest id of a node taken from a request: a node's name, never an object
MAX_NODE = 140
# How many folders a listing gives at most, and how many rows the Drive is asked for at once
MAX_FOLDERS = 500
PAGE = 200
# How many times a call is made again when the Drive says two writers met (`ensure_folder`, `store_file`)
ATTEMPTS = 3
# A file name the Drive can store: what a sender wrote, without what would cut a path
UNSAFE_IN_NAME = str.maketrans({"/": "-", "\\": "-", "\x00": "", "\r": " ", "\n": " ", "\t": " "})
# What the picker shows apart from the folders: what other people shared with the person
SHARED_WITH_ME = "__shared_with_me__"

# What suite publishes of the Drive and this module calls (`available()` looks for them)
PUBLISHED = (
	"ensure_folder",
	"store_file",
	"read_file",
	"check",
	"node_url",
	"personal_root_for",
	"ensure_personal_root",
)
# What suite keeps private, by the part of the Drive it is in: the one list of what this app imports of it (`_core`)
PRIVATE = {
	"nodes": "suite.drive._core.nodes",
	"roots": "suite.drive._core.roots",
	"framework": "suite.drive.framework",
	"craft": "suite.drive.wopi.craft",
}


# ── the two doors ────────────────────────────────────────────────────────────────────────────────────────────────


def available() -> bool:
	"""Whether suite is installed here with the Drive of 0.1.0 (its interface has the calls this module makes)."""
	if "suite" not in frappe.get_installed_apps():
		return False
	try:
		from suite import drive
	except ImportError:
		return False
	return all(hasattr(drive, name) for name in PUBLISHED)


def _require():
	if not available():
		frappe.throw(_("The Drive is not installed on this instance"))


def _drive():
	"""What suite publishes: the only interface it supports for code outside of it."""
	from suite import drive

	return drive


def _core(part: str):
	"""What suite keeps private, by its part (`PRIVATE`). The one place of this app that imports `suite.drive._core`,
	`suite.drive.framework` or `suite.drive.wopi`."""
	return import_module(PRIVATE[part])


def _principals():
	"""Who the Drive says the session's person is: themself, their groups, and every account."""
	return _core("framework").principals_for(frappe.session.user)


def _shared_root():
	"""The node of the organisation's shared Drive, or None when the site has none."""
	roots_of_suite = _core("roots")
	return roots_of_suite.active_root_for(kind=roots_of_suite.SHARED)


# ── one node, and the rights on it ───────────────────────────────────────────────────────────────────────────────


def describe(node) -> frappe._dict | None:
	"""What the Drive holds of a node, with no right asked (the caller asks it where it matters): `title`, `kind`,
	`state`, `parent_node`, `root`, `size`, `mime`, `owner`, `modified`. None when it is gone, or when `node` is no name
	of one: a name, never an object that would become the filters of a query."""
	if not isinstance(node, str) or not node or len(node) > MAX_NODE:
		return None
	try:
		return _core("nodes").stored(node)
	except _drive().DriveNotFound:
		return None


def _folder(node):
	"""The node when it is an active folder (or root), else None."""
	row = describe(node)
	if not row or row.kind not in _core("nodes").FOLDER_KINDS or row.state != "Active":
		return None
	return row


def _can(node, role: str) -> bool:
	"""Whether the Drive lets the person do `role` (`"UPLOAD"`, `"READ"` or `"EDIT"`, its own constants) on the node.
	A name that is no node's, or a site with no Drive, is a no: nothing of suite is asked before that is known."""
	if not isinstance(node, str) or not node or len(node) > MAX_NODE or not available():
		return False
	drive = _drive()
	try:
		drive.check(node, getattr(drive, role))
	except (drive.DriveError, frappe.PermissionError):
		return False
	return True


def can_upload(folder) -> bool:
	"""Whether the person may add to the folder (the Drive's own rule: their folder, a grant, a share; a refusal wins)."""
	return _can(folder, "UPLOAD")


def can_read(node) -> bool:
	return _can(node, "READ")


def usable_file(node):
	"""The file `node` ({name, file_name, folder, …}) while it is a file of the Drive, neither in its bin nor under a
	folder that is (a node follows the state of the tree it is in), that the person may write; else None."""
	row = describe(node)
	if not row or row.kind != "file" or row.state != "Active" or not _can(row.name, "EDIT"):
		return None
	return _file_entry(row)


def _file_entry(row) -> frappe._dict:
	"""A file as the callers of this app name it: what the old webmail read of a `File`."""
	return frappe._dict(
		name=row.name,
		title=row.title,
		file_name=row.title,
		folder=row.parent_node,
		mime_type=row.mime,
		file_size=row.size,
	)


# ── the picker's folders ─────────────────────────────────────────────────────────────────────────────────────────


def _has_subfolders(folder) -> bool:
	return bool(frappe.db.exists("Drive Node", {"parent_node": folder, "kind": "folder", "state": "Active"}))


def _title_of(row) -> str:
	"""A folder as the picker names it: a root is « My Drive » (the person's own) or « Shared Drive » (the organisation's)."""
	if row.kind == "root":
		return (
			_("My Drive")
			if row.name == _drive().personal_root_for(frappe.session.user)
			else _("Shared Drive")
		)
	return row.title


def _entry(row, kind="folder", title=None, path=None):
	return {
		"name": row.name,
		"title": title or _title_of(row),
		"kind": kind,
		"can_write": can_upload(row.name),
		"has_children": _has_subfolders(row.name),
		"path": path,
	}


def _path(row) -> str:
	"""« My Drive / Clients / Garage » for a folder found by a search: where it is, in the person's words."""
	home, shared = _drive().personal_root_for(frappe.session.user), _shared_root()
	parts = []
	current = row
	for _depth in range(PATH_DEPTH):
		if current.name == home:
			parts.append(_("My Drive"))
			break
		if current.kind == "root":
			# The organisation's Drive, or the Drive of somebody who shared this with the person
			parts.append(_("Shared Drive") if current.name == shared else _("Shared with me"))
			break
		parts.append(current.title)
		current = describe(current.parent_node)
		if not current:
			break
	return " / ".join(reversed(parts))


def _collect(fetch, limit=MAX_FOLDERS) -> list:
	"""The rows of the pages `fetch(cursor)` gives, until there is no next page or `limit` rows."""
	rows, cursor = [], None
	while len(rows) < limit:
		page = fetch(cursor)
		rows += page["rows"]
		cursor = page.get("next_cursor")
		if not cursor:
			break
	return rows[:limit]


def _subfolders(parent) -> list:
	nodes = _core("nodes")
	return _collect(
		lambda cursor: nodes.children(
			_principals(), parent, cursor=cursor, limit=PAGE, listing_types=("folder",)
		)
	)


def _shared_folders() -> list:
	"""Folders shared with the person (or a group of theirs), not their own: the Drive's own view."""
	nodes = _core("nodes")
	return _collect(
		lambda cursor: nodes.views(
			_principals(), "shared", cursor=cursor, limit=PAGE, listing_types=("folder",)
		)
	)


def roots() -> list[dict]:
	"""Where the folder tree starts for this person: their own Drive, the shared Drive, what was shared with them."""
	_require()
	out = []
	mine = _drive().personal_root_for(frappe.session.user)
	if mine:
		out.append(_entry(describe(mine), kind="home", title=_("My Drive")))
	shared = _shared_root()
	if shared and can_read(shared):
		out.append(_entry(describe(shared), kind="shared_drive", title=_("Shared Drive")))
	if _shared_folders():
		out.append(
			{
				"name": SHARED_WITH_ME,
				"title": _("Shared with me"),
				"kind": "shared_with_me",
				"can_write": False,
				"has_children": True,
				"path": None,
			}
		)
	return out


def children(parent) -> list[dict]:
	"""The subfolders of `parent` the person may see, with whether they may file into each."""
	_require()
	if parent == SHARED_WITH_ME:
		return [_entry(row) for row in _shared_folders()]
	row = _folder(parent)
	if not row or not can_read(row.name):
		frappe.throw(_("This folder no longer exists in the Drive"), frappe.DoesNotExistError)
	return [_entry(folder) for folder in _subfolders(row.name)]


def search(text, limit=30) -> list[dict]:
	"""Folders whose name contains `text`, among those the person may file into, with their path."""
	text = text.strip() if isinstance(text, str) else ""
	if not text:
		return []
	page = _core("nodes").views(_principals(), "search", limit=PAGE, term=text, listing_types=("folder",))
	out = []
	for row in page["rows"]:
		if can_upload(row.name):
			out.append(_entry(row, path=_path(row)))
			if len(out) >= limit:
				break
	return out


def folder_entry(folder):
	"""One folder as the picker shows it, or None if it is gone or may no longer be filed into."""
	row = _folder(folder)
	if not row or not can_upload(row.name):
		return None
	return _entry(row, path=_path(row))


def home() -> str:
	"""The node of the person's own Drive, made the first time. Refused for an account that has none (a guest,
	Administrator): the Drive gives its own Drive to people only."""
	_require()
	node = _drive().ensure_personal_root(frappe.session.user)
	if not node:
		frappe.throw(_("This account has no Drive of its own"), frappe.PermissionError)
	return node


def ensure_folder(parent, title) -> str:
	"""The folder `title` that the person made below `parent`, made when it is not there (the Drive's own call: a folder
	of the same name that somebody else made is theirs, and the new one takes a free name). Two first calls at once
	meet in the Drive, which refuses the second: it asks again and finds the first's."""
	drive = _drive()
	for attempt in range(ATTEMPTS):
		try:
			return drive.ensure_folder(parent, title)
		except drive.DriveConflict:
			if attempt == ATTEMPTS - 1:
				raise


def create_folder(parent, title):
	"""« New folder » in the picker: made by the Drive's own call (the right to add to the parent), returned as the
	picker shows a folder. A folder of the person's with that name already is that folder."""
	_require()
	row = _folder(parent)
	if not row:
		frappe.throw(_("This folder no longer exists in the Drive"), frappe.DoesNotExistError)
	if not can_upload(row.name):
		frappe.throw(_("You cannot add files to this folder of the Drive"), frappe.PermissionError)
	return _entry(describe(ensure_folder(row.name, safe_name(title))))


def listing(folder=None, search=None, limit=20) -> dict:
	"""A folder's subfolders and files (the person's own Drive without a folder), or a search across what they may
	read, as the Drive lists them with its own rules of access. For the composer's « From the Drive »."""
	_require()
	nodes = _core("nodes")
	search = search.strip() if isinstance(search, str) else ""
	drive = _drive()
	try:
		if search:
			rows = nodes.views(_principals(), "search", limit=PAGE, term=search)["rows"]
		else:
			row = _folder(folder) if folder else None
			if folder and (not row or not can_read(row.name)):
				raise drive.DriveNotFound(folder)
			parent = row.name if row else drive.personal_root_for(frappe.session.user) or _shared_root()
			rows = (
				_collect(
					lambda cursor: nodes.children(
						_principals(), parent, cursor=cursor, limit=PAGE, order_by="modified", ascending=False
					),
					limit=PAGE,
				)
				if parent
				else []
			)
	except drive.DriveError:
		frappe.throw(_("This folder no longer exists in the Drive"), frappe.DoesNotExistError)
	folders = sorted(
		(
			{"name": r.name, "title": r.title, "modified": r.modified}
			for r in rows
			if r.kind in ("folder", "root")
		),
		key=lambda f: (f["title"] or "").lower(),
	)
	found = [
		{
			"name": r.name,
			"title": r.title,
			"file_size": r.size,
			"mime_type": r.mime,
			"modified": r.modified,
		}
		for r in rows
		if r.kind == "file"
	]
	return {"folders": folders, "files": found[: int(limit)]}


# ── bytes ────────────────────────────────────────────────────────────────────────────────────────────────────────


def safe_name(file_name) -> str:
	"""A title the Drive keeps: what a sender wrote, without what would cut a path, MAX_NAME characters at most (the
	Drive may number it)."""
	name = (file_name or "").translate(UNSAFE_IN_NAME).strip(" .") or "attachment"
	stem, ext = os.path.splitext(name)
	return stem[: MAX_NAME - len(ext)] + ext


def deposit(payload: bytes, file_name: str, folder: str):
	"""Put `payload` in the Drive folder `folder` as `file_name`, with the person's own right to add to it. Returns the
	file ({name, file_name, folder, …}): the title is the one the Drive gave, which is `file_name` when it was free and
	numbered (« Facture (2).pdf ») when it was not.

	The Drive (`store_file`) keeps the bytes once whatever their names, charges the quota of the folder's root and
	refuses what does not fit; nothing is written but through it. It commits nothing: the request's end does."""
	_require()
	drive = _drive()
	row = _folder(folder)
	if not row:
		frappe.throw(_("This folder no longer exists in the Drive"), frappe.DoesNotExistError)
	if not can_upload(row.name):
		frappe.throw(_("You cannot add files to this folder of the Drive"), frappe.PermissionError)
	title = safe_name(file_name)
	for attempt in range(ATTEMPTS):
		try:
			node = drive.store_file(row.name, title, io.BytesIO(payload))
			break
		except drive.DriveConflict:
			# A title taken while the bytes were stored: the Drive says so, and the next call gives a free one
			if attempt == ATTEMPTS - 1:
				raise
	return _file_entry(describe(node))


def read(name):
	"""(file name, MIME type, bytes) of a Drive file the person may read: for attaching it to a message."""
	_require()
	# A file's name, never an object a request slipped in (`describe`)
	row = describe(name)
	if not row or row.kind != "file" or row.state != "Active":
		frappe.throw(_("This file no longer exists in the Drive"), frappe.DoesNotExistError)
	if not can_read(row.name):
		frappe.throw(_("You cannot read this file of the Drive"), frappe.PermissionError)
	stream, mime = _drive().read_file(row.name)
	try:
		content = stream.read()
	finally:
		stream.close()
	return row.title, mime or row.mime or "application/octet-stream", content


def file_url(node) -> str:
	"""Where the Drive opens the node (a file in its page, an editor's included): the Drive's own address."""
	return _drive().node_url(node)


def folder_url(node) -> str:
	return _drive().node_url(node)


# ── the Drive's editors ──────────────────────────────────────────────────────────────────────────────────────────


def _craft(call, default):
	"""What the Drive's editors say (`call(craft)`), or `default` where this suite has none."""
	try:
		return call(_core("craft"))
	except ImportError:
		return default


def editors() -> dict:
	"""The Craft editors this site has a build of, with their versions ({"word": "1.4", …}); none without."""
	return _craft(lambda craft: craft.get_installed_editors(), {}) or {}


def opened_extensions() -> dict:
	"""Which extension opens in which editor here ({"docx": "word", "csv": "sheet", …}): what the editors write back
	and what they import."""
	return _craft(lambda craft: craft.opened_extensions(), {}) or {}


def saved_from(node) -> list:
	"""The files a save of the imported document `node` made, newest first, that are in the Drive and that the person
	may write."""
	if not isinstance(node, str) or not node:
		return []
	return _craft(lambda craft: craft.saved_from(node), []) or []


# ── the contract ─────────────────────────────────────────────────────────────────────────────────────────────────

# What this module calls: the dotted name, the parameters it passes by position (in order), and by keyword.
CALLS = (
	("suite.drive.ensure_folder", ("parent", "title"), ()),
	("suite.drive.store_file", ("parent", "title", "stream"), ()),
	("suite.drive.read_file", ("node",), ()),
	("suite.drive.check", ("node", "role"), ()),
	("suite.drive.node_url", ("node",), ()),
	("suite.drive.personal_root_for", ("user",), ()),
	("suite.drive.ensure_personal_root", ("user",), ()),
	("suite.drive.framework.principals_for", ("user",), ()),
	("suite.drive._core.roots.active_root_for", (), ("kind",)),
	("suite.drive._core.nodes.stored", ("node",), ()),
	(
		"suite.drive._core.nodes.children",
		("principals", "parent"),
		("cursor", "limit", "order_by", "ascending", "listing_types"),
	),
	("suite.drive._core.nodes.views", ("principals", "name"), ("cursor", "limit", "term", "listing_types")),
	("suite.drive.wopi.craft.get_installed_editors", (), ()),
	("suite.drive.wopi.craft.opened_extensions", (), ()),
	("suite.drive.wopi.craft.saved_from", ("file_id",), ()),
)
# The names this module reads of suite besides calls: a constant of a module, the roles and errors of the interface.
NAMES = (
	("suite.drive._core.roots", ("SHARED",)),
	("suite.drive._core.nodes", ("FOLDER_KINDS",)),
	("suite.drive", ("DriveError", "DriveNotFound", "DriveConflict", "READ", "UPLOAD", "EDIT")),
)
# The columns this module reads of the Drive's tables.
FIELDS = (("Drive Node", ("parent_node", "kind", "state", "title", "size", "mime", "modified", "owner")),)


def _signature_problem(path: str, positional, keywords) -> str | None:
	module_name, _dot, name = path.rpartition(".")
	try:
		function = getattr(import_module(module_name), name)
	except (ImportError, AttributeError) as exc:
		return f"{path}: not found ({exc.__class__.__name__})"
	# A web method is wrapped: its own signature is behind the wrapper
	parameters = inspect.signature(inspect.unwrap(function)).parameters
	names = list(parameters)
	if names[: len(positional)] != list(positional):
		return f"{path}: the first parameters are {names[: len(positional)]}, this module passes {list(positional)}"
	takes_any_keyword = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values())
	missing = [word for word in keywords if word not in parameters and not takes_any_keyword]
	if missing:
		return f"{path}: no parameter {missing}"
	return None


def contract_problems() -> list[str]:
	"""Where suite no longer matches what this module calls or reads: one line each, empty when all holds."""
	problems = [problem for call in CALLS if (problem := _signature_problem(*call)) is not None]
	for module_name, wanted in NAMES:
		try:
			module = import_module(module_name)
		except ImportError as exc:
			problems.append(f"{module_name}: not found ({exc.__class__.__name__})")
			continue
		problems += [f"{module_name}.{name}: not found" for name in wanted if not hasattr(module, name)]
	for doctype, columns in FIELDS:
		if not frappe.db.exists("DocType", doctype):
			problems.append(f"{doctype}: no such doctype")
			continue
		problems += [
			f"{doctype}.{column}: no such column"
			for column in columns
			if not frappe.db.has_column(doctype, column)
		]
	for part, module_name in PRIVATE.items():
		try:
			import_module(module_name)
		except ImportError as exc:
			problems.append(f"{module_name} ({part}): not found ({exc.__class__.__name__})")
	return problems
