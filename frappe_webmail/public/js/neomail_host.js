// Copyright (c) 2026, Neoservice and contributors
// For license information, please see license.txt

/*
 * What a page that frames NeoMail's browser build gives it. The build reads these from the page that frames it (same
 * origin, apps/mailcraft-web/src/host.rs of bvisible/mailcraft):
 * - `window.mailcraftJmap`: the person's mailboxes, their language, the product's name, where signatures are written;
 * - `window.mailcraftJmapRenew()`: new facade tokens for the page's desk session, when the build's were refused;
 * - `window.mailcraftFetchUrl(url)`: a picture on the web that a message links to, fetched by the server;
 * - `window.mailcraftNoraOpen(path)`: a page of the instance that a card or a link of Nora's pane leads to, in a new tab.
 * And what the page and the build tell each other by `postMessage` on their common origin: the build says whether it
 * holds unsent work (`mailcraft:dirty`) and, with `chrome: "menu"`, where it is (`mailcraft:state`), which the desk's
 * page turns into the desk's menu (`navSections`); the page asks it to do things (`mailcraft:command`, `commander`).
 * Where the desk's page offers them, the build hands it a message to share (`shareOf`, `chatOf`) or to give as a task
 * (`shareOf`), or an attachment to file in the Drive, in the scanned documents or in an editor (`attachmentOf`).
 * The contract: neoffice-apps, docs/neomail-desk-menu-contract.md.
 *
 * /neomail (www/neomail.html) and the desk's page /app/neomail (page/neomail/neomail.js) both include this file where
 * they are rendered (Jinja's include, Frappe's render_include): it holds no template delimiter of Jinja.
 */
window.neomailHost = (function () {
	const RENEW = "/api/method/frappe_webmail.mailcraft_jmap.renew";
	const PICTURE = "/api/method/frappe_webmail.mailcraft_jmap.picture";
	// The pictures asked of the server at once, and how long one waits for its turn when the server is busy.
	const AT_ONCE = 2;
	const PATIENCE_MS = 50000;

	// Frappe's answer to a page whose CSRF token is no longer its session's.
	async function refusedAsStale(answer) {
		if (answer.status !== 400) return false;
		try {
			return (await answer.clone().json()).exc_type === "CSRFTokenError";
		} catch (e) {
			return false;
		}
	}

	/*
	 * Give the build on `win` (the page's window) what it reads there: `handover` as `mailcraftJmap`, the renewal and
	 * the pictures' fetching. `options.sessionEnded` is what a picture refused for an ended session says, in the
	 * person's language; `options.onSession(alive)` is told when a renewal finds the desk session ended, or this page's
	 * CSRF token a session's that another sign-in replaced (false: the page offers to sign in again and come back), and
	 * when a renewal went through (true).
	 */
	function install(win, handover, options) {
		const opts = options || {};
		const told = (alive) => opts.onSession && opts.onSession(alive);
		win.mailcraftJmap = handover;

		// A page of the instance that a card or a link of Nora's pane leads to (a path such as `/app/…` or `/drive/f/…`,
		// checked by the build and again here), opened in a new tab on the person's click (nora.rs of mailcraft-web).
		win.mailcraftNoraOpen = function (path) {
			const asked = String(path || "");
			if (asked.length > 2048 || !/^\/(?![\/\\])[^\s\\]*$/.test(asked)) return;
			win.open(asked, "_blank", "noopener");
		};

		// New facade tokens for this page's session, when the build's were refused (MailCraft calls it, then retries).
		async function renew() {
			const answer = await win.fetch(RENEW, {
				method: "POST",
				credentials: "same-origin",
				headers: {
					Accept: "application/json",
					"X-Frappe-CSRF-Token": (win.frappe && win.frappe.csrf_token) || "",
				},
			});
			// The sign-in page sends someone signed in straight back, with a page that has the new session's token.
			if (answer.status === 401 || answer.status === 403 || (await refusedAsStale(answer)))
				told(false);
			if (!answer.ok) return null;
			told(true);
			return (await answer.json()).message || null;
		}
		win.mailcraftJmapRenew = renew;
		delete win.mailcraftFetchUrl;

		// The pictures on the web a message links to, once the person asked MailCraft to show them: a page can't read
		// another site's bytes, so the server fetches them (mailcraft_jmap.picture, under MailCraft's own rules), with
		// the facade's token and never this page's cookie. Two at a time; the server fetches only a few at once for the
		// whole instance and answers 503 to one more, asked again a moment later. A promise of { status, contentType,
		// bytes }, or a failure whose message MailCraft shows where the picture would have been.
		const first = ((handover && handover.accounts) || []).find((a) => a.secret);
		if (!first) return;
		let token = first.secret;
		// The framed build renews its tokens through the page: the pictures take the new one too.
		win.mailcraftJmapRenew = async function () {
			const answer = await renew();
			const fresh = ((answer && answer.accounts) || []).find((a) => a.secret);
			if (fresh) token = fresh.secret;
			return answer;
		};
		let flying = 0;
		const waiting = [];
		const turn = () =>
			new Promise((go) => (flying < AT_ONCE ? (flying++, go()) : waiting.push(go)));
		const done = () => {
			const next = waiting.shift();
			if (next) next();
			else flying--;
		};
		const pause = (ms) => new Promise((go) => win.setTimeout(go, ms));
		const ask = (url) =>
			win.fetch(PICTURE, {
				method: "POST",
				credentials: "omit",
				cache: "no-store",
				referrerPolicy: "no-referrer",
				headers: {
					Authorization: "Bearer " + token,
					"Content-Type": "application/json",
					Accept: "image/*, application/json",
				},
				body: JSON.stringify({ url: String(url) }),
			});
		win.mailcraftFetchUrl = async function (url) {
			const since = Date.now();
			await turn();
			try {
				let renewed = false;
				for (;;) {
					const answer = await ask(url);
					if (answer.ok) {
						const bytes = new Uint8Array(await answer.arrayBuffer());
						return {
							status: answer.status,
							contentType: answer.headers.get("Content-Type") || "",
							bytes,
						};
					}
					// The token was refused (it expired with the cache, or after twelve hours): a new one, once.
					if ((answer.status === 401 || answer.status === 403) && !renewed) {
						renewed = true;
						await win.mailcraftJmapRenew();
						continue;
					}
					if (answer.status === 503 && Date.now() - since < PATIENCE_MS) {
						await pause(400 + Math.random() * 600);
						continue;
					}
					// Refused again with a new token: the session itself ended (the page's banner says it too).
					if (answer.status === 401 || answer.status === 403)
						throw new Error(opts.sessionEnded || "");
					let detail = "";
					try {
						detail = (await answer.json()).detail || "";
					} catch (e) {
						// No detail: the status says it
					}
					throw new Error(detail || "HTTP " + answer.status);
				}
			} finally {
				done();
			}
		};
	}

	/*
	 * Hear what the build in `frame` tells the page: `handlers[type](data)` for each message whose `type` it names, taken
	 * only from that frame's window and from the page's own origin (another page's frame, another site, or anything
	 * that is not such a message is ignored). Returns what stops listening.
	 */
	function listen(win, frame, handlers) {
		function heard(event) {
			if (!frame.contentWindow || event.source !== frame.contentWindow) return;
			if (event.origin !== win.location.origin) return;
			const data = event.data;
			if (!data || typeof data !== "object" || typeof data.type !== "string") return;
			if (!Object.prototype.hasOwnProperty.call(handlers, data.type)) return;
			handlers[data.type](data);
		}
		win.addEventListener("message", heard);
		return () => win.removeEventListener("message", heard);
	}

	/*
	 * NeoMail in the desk's own light or dark, not the computer's: inside a frame, `prefers-color-scheme` answers the
	 * frame's `color-scheme`, so the build's « Use system setting » (its default) follows the desk. The desk writes its
	 * theme on <html data-theme> ("light" or "dark", its « Automatic » resolved to one of them); the frame follows each
	 * change. A person who chose Light or Dark in NeoMail's own options keeps it. Returns what stops following.
	 * (29.10: on a computer in dark mode, NeoMail drew itself dark beside a light desk.)
	 */
	function followDeskTheme(doc, frame, Observer) {
		const root = doc.documentElement;
		const apply = () => {
			frame.style.colorScheme =
				root.getAttribute("data-theme") === "dark" ? "dark" : "light";
		};
		apply();
		if (typeof Observer !== "function") return () => {};
		const watch = new Observer(apply);
		watch.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
		return () => watch.disconnect();
	}

	/*
	 * The height that makes a page's frame end at the bottom of what shows, from the box's top (`boxTop`): the inside
	 * of NeoCockpit's panel (`panel`: its bottom, less its bottom border and padding; null without NeoCockpit) or the
	 * window's bottom (`windowHeight`), whichever is higher, less the page body's bottom padding (`bodyPaddingBottom`).
	 * None of it changes with the box's own height, so fitting again gives the same height. 300 pixels at least.
	 */
	function frameHeight(measured) {
		const panel = measured.panel;
		const inside = panel ? panel.bottom - panel.borderBottom - panel.paddingBottom : Infinity;
		const bottom = Math.min(inside, measured.windowHeight);
		return Math.max(300, Math.round(bottom - measured.bodyPaddingBottom - measured.boxTop));
	}

	// The icons of NeoMail's special folders in the desk's menu, as the webmail's folders have them (FolderTree.vue).
	const ROLE_ICONS = {
		inbox: "lucide-inbox",
		sent: "lucide-send",
		drafts: "lucide-file-pen",
		archive: "lucide-archive",
		spam: "lucide-shield-alert",
		trash: "lucide-trash-2",
		// Mail that waits to go out: a letter, neither Sent's plane nor the clock of « Plus tard » (the cockpit's menu draws
		// no `send-horizontal` nor an outbox of Lucide's)
		outbox: "lucide-mail",
		// « Plus tard », the folder its server keeps put-away messages in (NeoMail's `snoozed`): the clock of NeoMail's own
		// quick action, so that the folder and the button that fills it look alike
		snoozed: "lucide-clock",
	};
	// NeoMail's views, in its order, and their icons (lucide names, without the prefix the menu's items take).
	const VIEW_ICONS = {
		mail: "mail",
		calendar: "calendar",
		people: "users",
		notes: "sticky-note",
	};
	const VIEWS = Object.keys(VIEW_ICONS);
	// Synk, the instance's Raven, an icon the desk's page adds after NeoMail's views (neoffice-apps,
	// docs/raven-in-neomail-study.md, section 8): on the web, Raven's own app, opened in a tab of its own.
	const SYNK = { view: "synk", icon: "message-circle", address: "/raven" };
	// The deepest a folder is drawn under its parents.
	const MAX_DEPTH = 8;

	/*
	 * The number NeoMail's own pane shows beside a folder, as the menu's badge: its `count` (a total in brackets, `[4]`;
	 * nothing when the pane shows none), or, from a NeoMail that does not say it, its unread messages.
	 */
	function badgeOf(folder) {
		if (!folder) return undefined;
		if (Object.prototype.hasOwnProperty.call(folder, "count")) {
			const count = folder.count;
			if (!count || typeof count.value !== "number") return undefined;
			return count.kind === "total" ? "[" + count.value + "]" : count.value;
		}
		return typeof folder.unread === "number" && folder.unread > 0 ? folder.unread : undefined;
	}

	/*
	 * NeoMail's views as the menu shows them: those it offers here (`views`, in its order; the four from a NeoMail
	 * that does not say), each with its name (`texts[view]`), its icon, whether it is in front, and its click; then the
	 * page's own (`page.views`: {view, title, icon, badge, onClick}, Synk). While one of the page's is in front
	 * (`page.front`, its `view`), it is the one lit, and none of NeoMail's.
	 */
	function viewsOf(state, send, texts, page) {
		const now = state || {};
		const own = page || {};
		const offered = Array.isArray(now.views)
			? now.views.filter((view) => VIEW_ICONS[view])
			: VIEWS;
		const views = offered.map((view) => ({
			view,
			title: texts[view],
			icon: VIEW_ICONS[view],
			active: !own.front && now.module === view,
			onClick: () => send("view." + view, {}),
		}));
		for (const extra of Array.isArray(own.views) ? own.views : []) {
			views.push({ ...extra, active: own.front === extra.view });
		}
		return views;
	}

	/*
	 * The views as the menu's dock draws them: a row of icons always in sight, their names as tooltips, a view's
	 * number (Synk's unread messages) as its badge.
	 */
	function viewDock(state, send, texts, page) {
		return viewsOf(state, send, texts, page).map((view) => {
			const item = {
				id: view.view,
				title: view.title,
				icon: view.icon,
				active: view.active,
				onClick: view.onClick,
			};
			if (view.badge !== undefined) item.badge = view.badge;
			return item;
		});
	}

	/* Raven's unread messages as Synk's badge: the sum of `get_unread_count_for_channels`, none at 0, « 99+ » above 99. */
	function synkBadge(counts) {
		const count = (row) =>
			row && Number.isFinite(row.unread_count) && row.unread_count > 0
				? row.unread_count
				: 0;
		const total = (Array.isArray(counts) ? counts : []).reduce(
			(sum, row) => sum + count(row),
			0
		);
		if (!total) return undefined;
		return total > 99 ? "99+" : total;
	}

	/*
	 * Whether one of Raven's `raven:unread_channel_count_updated` events may change the person's unread messages, so that
	 * the page asks for them again; the rules Neodesk follows (neoffice-mobile, apps/mobile/hooks/useDesktopChat.ts):
	 * - a read on another screen (`track_visit`) does;
	 * - one's own message never does (Raven counts only the others');
	 * - a direct message does: Raven sends it to its two people's rooms only;
	 * - a channel's message is broadcast to everyone holding the Raven role, its text left out: it does only in a channel
	 *   the person is a member of (`mine`, a Set of channel names; while the page does not know them, it does).
	 */
	function synkCountMoved(event, me, mine) {
		if (!event || typeof event !== "object") return false;
		if (event.event_type === "track_visit") return true;
		if (me && event.sent_by === me) return false;
		if (event.is_dm_channel) return true;
		if (!(mine instanceof Set)) return true;
		return mine.has(event.channel_id);
	}

	/* The names of the person's channels and direct messages, from `get_all_channels` (its `channels`, `dm_channels`). */
	function synkChannels(answer) {
		const names = new Set();
		for (const list of [answer && answer.channels, answer && answer.dm_channels]) {
			for (const channel of Array.isArray(list) ? list : []) {
				if (channel && typeof channel.name === "string") names.add(channel.name);
			}
		}
		return names;
	}

	/*
	 * The desk menu's sections for what NeoMail said of itself (`mailcraft:state`): its own pane, in its order.
	 * Favourites first (`texts.favorites`), when it has any (with several mailboxes, each named by its mailbox first:
	 * an inbox by its address alone, its icon saying the rest, another folder by its address and its name; NeoMail's
	 * own « Boîte de réception - ada@… » was cut to « Boîte de réception - a… » in the menu's narrow column, 29.10);
	 * then one section per mailbox, titled with its address, with
	 * every folder of it in NeoMail's order, under its parent (`depth`); then, unless the menu draws them in its dock
	 * (`options.dock`), the views as small items at the end. A folder's badge is the number NeoMail's pane shows
	 * (badgeOf), an inbox's in the accent. A click asks NeoMail through `send(name, params, from)`: `folder.select`
	 * for a folder, `from` saying the list it was chosen from ("favorites" or "mailbox"; a folder NeoMail cannot open
	 * has no click), `view.*` for a view.
	 *
	 * The folder shown is marked once, while Mail is in front: in the list it was chosen from (`options.chosen`, the
	 * page's last click: {account, folder, from}), else, when NeoMail changed folder by itself, in its mailbox's
	 * section; never while one of the page's own views is in front (`options.page`, as viewsOf takes it). The cockpit's
	 * sections cannot be folded. A right-click on a folder goes to `options.folderMenu(event, account, folder)`, the
	 * folder as NeoMail says it (a page without one leaves it to the menu).
	 */
	function navSections(state, send, texts, options) {
		const now = state || {};
		const opts = options || {};
		const page = opts.page || {};
		const accounts = Array.isArray(now.accounts) ? now.accounts : [];
		const favorites = Array.isArray(now.favorites) ? now.favorites : [];
		const shown = (account, folder) =>
			!page.front &&
			now.module === "mail" &&
			folder != null &&
			account === now.account &&
			folder === now.folder;
		const chosen = opts.chosen;
		const fromFavorites =
			Boolean(chosen) &&
			chosen.from === "favorites" &&
			favorites.some((favorite) => shown(favorite.account, favorite.folder)) &&
			shown(chosen.account, chosen.folder);
		const tone = (role) => (role === "inbox" ? "accent" : undefined);
		const icon = (role) => ROLE_ICONS[role] || "lucide-folder";
		const select = (account, folder, from) => () =>
			send("folder.select", { account, folder }, from);
		const key = (account, folder) => JSON.stringify([account, folder]);
		const known = new Map();
		for (const box of accounts) {
			for (const folder of box.folders || []) known.set(key(box.email, folder.id), folder);
		}
		// A right-click on a folder, for a page that has a menu for it (folderActions)
		const menu = typeof opts.folderMenu === "function" ? opts.folderMenu : null;
		const several = accounts.length > 1;
		const favoriteLabel = (favorite, folder) => {
			if (!several || !folder || !favorite.account) return favorite.name;
			return folder.role === "inbox"
				? favorite.account
				: favorite.account + " · " + folder.name;
		};
		const nav = [];
		// « Toutes les boîtes » (NeoMail's `allInboxes`: its name, whether it is shown, the unread mail of the Inboxes; null
		// with one mailbox): first of the favourites, lit while NeoMail shows it, a click asks NeoMail for it.
		const all = now.allInboxes && typeof now.allInboxes === "object" ? now.allInboxes : null;
		const allItem = all && {
			label: String(all.name || ""),
			icon: "lucide-gallery-vertical-end",
			badge: typeof all.unread === "number" && all.unread > 0 ? all.unread : undefined,
			badgeTone: "accent",
			active: !page.front && now.module === "mail" && all.on === true,
			onClick: () => send("view.allInboxes", {}, "favorites"),
		};
		if (favorites.length || allItem) {
			const favoriteItems = favorites.map((favorite) => {
				const folder = known.get(key(favorite.account, favorite.folder));
				const role = (folder && folder.role) || null;
				return {
					label: favoriteLabel(favorite, folder),
					onContextMenu:
						menu && folder
							? (event) => menu(event, favorite.account, folder)
							: undefined,
					icon: icon(role),
					badge: badgeOf(folder || favorite),
					badgeTone: tone(role),
					active: fromFavorites && shown(favorite.account, favorite.folder),
					onClick: select(favorite.account, favorite.folder, "favorites"),
				};
			});
			nav.push({
				label: texts.favorites,
				items: allItem ? [allItem].concat(favoriteItems) : favoriteItems,
			});
		}
		for (const box of accounts) {
			const folders = Array.isArray(box.folders) ? box.folders : [];
			const parentOf = new Map(folders.map((folder) => [folder.id, folder.parent]));
			// The parents NeoMail listed above a folder, however its list is ordered (none twice, a loop ends there)
			const depth = (folder) => {
				const seen = new Set([folder.id]);
				let level = 0;
				for (
					let up = folder.parent;
					up != null && parentOf.has(up) && !seen.has(up);
					up = parentOf.get(up)
				) {
					seen.add(up);
					if (++level === MAX_DEPTH) break;
				}
				return level;
			};
			nav.push({
				label: box.email,
				items: folders.map((folder) => ({
					label: folder.name,
					icon: icon(folder.role),
					depth: depth(folder) || undefined,
					badge: badgeOf(folder),
					badgeTone: tone(folder.role),
					active: !fromFavorites && shown(box.email, folder.id),
					onClick:
						folder.selectable === false
							? undefined
							: select(box.email, folder.id, "mailbox"),
					onContextMenu: menu ? (event) => menu(event, box.email, folder) : undefined,
				})),
			});
		}
		if (!opts.dock) {
			nav.push({
				items: viewsOf(now, send, texts, page).map((view) => {
					const item = {
						label: view.title,
						icon: "lucide-" + view.icon,
						active: view.active,
						onClick: view.onClick,
					};
					if (view.badge !== undefined) item.badge = view.badge;
					return item;
				}),
			});
		}
		return nav;
	}

	/*
	 * The entries of a folder's right-click in the desk's menu ({action, label, disabled}), in NeoMail's own order: what
	 * NeoMail itself does not do to a JMAP mailbox's folders yet, which the page has the server do
	 * (frappe_webmail.neomail_folders.act). A special folder (a role: Inbox, Sent, Drafts, Trash, Junk, Archive) keeps
	 * its name and its place; Trash and Junk alone are emptied. Nothing for a mailbox shared with the person (`shared`:
	 * its owner sets it up) nor for a folder only NeoMail has (`local:…`, its Outbox). `texts`: the page's words.
	 * (29.10: nothing on a right-click, and nowhere left to make a folder.)
	 */
	function folderActions(folder, shared, texts) {
		if (!folder || shared || String(folder.id || "").startsWith("local:")) return [];
		const special = folder.role != null;
		const entries = [
			{ action: "create", label: texts.newFolder, disabled: false },
			{ action: "rename", label: texts.renameFolder, disabled: special },
			{ action: "delete", label: texts.deleteFolder, disabled: special },
			{ action: "read", label: texts.markAllRead, disabled: false },
		];
		if (folder.role === "trash" || folder.role === "spam") {
			entries.push({ action: "empty", label: texts.emptyFolder, disabled: false });
		}
		return entries;
	}

	/*
	 * What the page remembers of the menu's last folder click ({account, folder, from, id}) as NeoMail's states come:
	 * kept until NeoMail shows that folder (`seen`), then forgotten as soon as it shows another one, or another view,
	 * having gone there by itself. Coming back to the folder by itself, NeoMail has it lit in its mailbox's section.
	 */
	function followChoice(chosen, state) {
		if (!chosen) return null;
		const now = state || {};
		const showing =
			now.module === "mail" &&
			now.account === chosen.account &&
			now.folder === chosen.folder;
		if (showing) return chosen.seen ? chosen : { ...chosen, seen: true };
		return chosen.seen ? null : chosen;
	}

	// The keys of an address that ask the desk's NeoMail page to open something (intentOf): the webmail's own links
	// (Webmail.vue, applyUrlIntent: `account`, `folder`, `uid`, `compose`) and NeoMail's (`account`, `email`).
	const INTENT_KEYS = ["account", "folder", "uid", "email", "compose"];

	/*
	 * What an address's query asks the desk's NeoMail page to open: a new message ({compose: true}); a message by its
	 * JMAP id ({account, email}); a message as the webmail's links name it ({account, folder, uid}: the page asks the
	 * server its id); a folder ({account, folder}); null for nothing. A folder left out is the inbox's.
	 */
	function intentOf(search) {
		const query = new URLSearchParams(search || "");
		if (query.has("compose")) return { compose: true };
		const account = (query.get("account") || "").trim();
		if (!account) return null;
		const email = (query.get("email") || "").trim();
		if (/^E[0-9]+V[0-9]+Z[A-Za-z0-9_-]+$/.test(email)) return { account, email };
		const uid = (query.get("uid") || "").trim();
		const folder = (query.get("folder") || "").trim();
		if (/^[1-9][0-9]*$/.test(uid)) return { account, folder: folder || "INBOX", uid };
		if (folder) return { account, folder };
		return null;
	}

	/* Whether NeoMail has listed this folder of this mailbox in what it last said: it refuses one it has not. */
	function knowsFolder(state, account, folder) {
		const box = ((state && state.accounts) || []).find((known) => known.email === account);
		return Boolean(box) && (box.folders || []).some((known) => known.id === folder);
	}

	/* An address's query without the keys of its intent (what else it carries stays: `build`, `sample`). */
	function withoutIntent(search) {
		const query = new URLSearchParams(search || "");
		INTENT_KEYS.forEach((key) => query.delete(key));
		const rest = query.toString();
		return rest ? "?" + rest : "";
	}

	/*
	 * The message NeoMail's Share in Synk hands the page (`mailcraft:share`, where the handover says `share: true`), or
	 * the one it hands as a task (`mailcraft:task`, where it says `tasks: true`):
	 * {account, email}, a mailbox's address and an email id of the facade (`E<validity>V<uid>Z<folder>`); null for
	 * anything else. The server still says whether the mailbox is the person's (neomail_share.py, neomail_tasks.py).
	 */
	function shareOf(data) {
		const given = data || {};
		const account = typeof given.account === "string" ? given.account.trim() : "";
		const email = typeof given.email === "string" ? given.email.trim() : "";
		if (!account || account.length > 320 || !account.includes("@")) return null;
		if (email.length > 320 || !/^E[0-9]+V[0-9]+Z[A-Za-z0-9_-]+$/.test(email)) return null;
		return { account, email };
	}

	/*
	 * What NeoMail asks with `mailcraft:chat` (Chat in Synk): a message as `shareOf` takes one, and with whom,
	 * "sender" or "all"; null when it is not that.
	 */
	function chatOf(data) {
		const message = shareOf(data);
		const who = data && data.who;
		return message && (who === "sender" || who === "all") ? { ...message, who } : null;
	}

	/*
	 * A conversation's address in Synk as neomail_share.chat answers it (`/raven/dm-channel/<id>`,
	 * `/raven/<workspace>/<id>`, each part URL-encoded): a path of Raven's app, nothing else; null otherwise.
	 */
	function synkRoute(route) {
		return typeof route === "string" && /^\/raven(\/[A-Za-z0-9%._~-]+){2}$/.test(route)
			? route
			: null;
	}

	// What NeoMail may ask of an attachment, where the handover's `attachments` offers it (neomail_attachments.py).
	const ATTACHMENT_ACTIONS = ["drive", "scan", "edit", "open"];
	// The Drive's editors, by the extension they open (suite/drive/wopi/craft.py): product names, never translated. The
	// formats they write back (`edit`, a folder picked first), and those they import, which « Ouvrir dans » opens too
	// (`open`, neomail_attachments.open_in_editor) where the site's Drive does (the handover's `editors`).
	const EDITORS = { docx: "NeoDoc", xlsx: "NeoGrille", pptx: "NeoPrés", pdf: "NeoPDF" };
	const IMPORTED = {
		xls: "NeoGrille",
		xlsb: "NeoGrille",
		ods: "NeoGrille",
		csv: "NeoGrille",
		tsv: "NeoGrille",
		doc: "NeoDoc",
		odt: "NeoDoc",
		rtf: "NeoDoc",
	};

	/*
	 * What NeoMail asks of an attachment (`mailcraft:attachment`): {action ("drive", "scan" or "edit"), account, email
	 * (a message as `shareOf` takes one), attachment: {index, count, name, size, mime, cid}}, NeoMail's description of
	 * the file (`count`: how many attachments it sees in the message), which the server takes as hints only and checks
	 * against the message it reads itself; null for anything else. The name stays as NeoMail gave it, for the server:
	 * the page shows it through `fileLabel`.
	 */
	function attachmentOf(data) {
		const message = shareOf(data);
		const action = data && data.action;
		const given = data && data.attachment;
		if (
			!message ||
			!ATTACHMENT_ACTIONS.includes(action) ||
			!given ||
			typeof given !== "object"
		)
			return null;
		const count = (value, most) =>
			Number.isInteger(value) && value >= 0 && value <= most ? value : null;
		const text = (value, most) => (typeof value === "string" ? value.slice(0, most) : "");
		const index = count(given.index, 100000);
		const name = text(given.name, 1024);
		if (index === null || !name.trim()) return null;
		return {
			...message,
			action,
			attachment: {
				index,
				count: count(given.count, 100000),
				name,
				size: count(given.size, Number.MAX_SAFE_INTEGER),
				mime: text(given.mime, 255),
				cid: text(given.cid, 998),
			},
		};
	}

	/*
	 * An attachment's name as the page shows it: its last part, without what changes how a name reads unseen
	 * (controls, right-to-left overrides and their kin), 140 characters at most; « attachment » when nothing is left.
	 */
	function fileLabel(name) {
		const last = String(name || "")
			.replace(/\\/g, "/")
			.split("/")
			.pop();
		const shown = last.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, "").trim();
		return (shown.length > 140 ? shown.slice(0, 139) + "…" : shown) || "attachment";
	}

	/*
	 * The editor of the Drive that opens a file named `name`, by its extension: {extension, product}, or null; one that
	 * imports it too with `imported` (« Ouvrir dans » only, never « Enregistrer et ouvrir », which writes it back).
	 */
	function editorOf(name, imported) {
		// (From the whole name: the label cuts a long one, its extension with it.)
		const whole = String(name || "")
			.replace(/\\/g, "/")
			.split("/")
			.pop()
			.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, "")
			.trim();
		const parts = whole.split(".");
		const extension = parts.length > 1 ? parts.pop().toLowerCase() : "";
		const own = (table) => Object.prototype.hasOwnProperty.call(table, extension);
		if (own(EDITORS)) return { extension, product: EDITORS[extension] };
		if (imported && own(IMPORTED)) return { extension, product: IMPORTED[extension] };
		return null;
	}

	/* A size in bytes as people read it (« 12.4 KB »); empty for none. */
	function sizeLabel(bytes) {
		if (!Number.isFinite(bytes) || bytes <= 0) return "";
		const units = ["B", "KB", "MB", "GB"];
		const i = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
		return `${(bytes / 1024 ** i).toFixed(i ? 1 : 0)} ${units[i]}`;
	}

	/*
	 * A file or a folder of the Drive as the server answers one (a folder `/drive/f/<name>`, a file `/d/<name>`; the
	 * older `/drive/d/<name>` too): that path and nothing else, which the page may open; null otherwise.
	 */
	function driveUrl(url) {
		return typeof url === "string" && /^\/(?:drive\/[fd]|d)\/[A-Za-z0-9_-]+$/.test(url)
			? url
			: null;
	}

	/* A scanned document's page in the desk, from its name as the server answers it; null without one. */
	function scanUrl(name) {
		return typeof name === "string" && name && name.length <= 140
			? "/app/document-scan/" + encodeURIComponent(name)
			: null;
	}

	/*
	 * Where the person may share a message, as the share dialog lists them (neomail_share.destinations: {channels:
	 * [{id, label, private}], people: [{id, label}]}): the channels first, « # name », then the people by name, each
	 * with what `share` takes (`channel:<id>`, `user:<id>`).
	 */
	function shareChoices(found) {
		const lists = found || {};
		const channels = Array.isArray(lists.channels) ? lists.channels : [];
		const people = Array.isArray(lists.people) ? lists.people : [];
		const named = (entry) =>
			entry && typeof entry.id === "string" && entry.id && typeof entry.label === "string";
		return [
			...channels
				.filter(named)
				.map((c) => ({ value: "channel:" + c.id, label: "# " + c.label })),
			...people.filter(named).map((p) => ({ value: "user:" + p.id, label: p.label })),
		];
	}

	/* The JMAP id of the mailbox an email id of the facade names (`E<validity>V<uid>Z<folder>`, `M<folder>`). */
	function mailboxOfEmail(id) {
		const found = /^E[0-9]+V[0-9]+Z([A-Za-z0-9_-]+)$/.exec(String(id || ""));
		return found ? "M" + found[1] : null;
	}

	// What the webmail's address opens that NeoMail has no equivalent of yet: its signatures, filters and automations
	// (page/neomail/neomail.py, WEBMAIL_ONLY).
	const WEBMAIL_ONLY = ["signatures", "filters", "automations"];
	// What both pages open alike: the signature builder (page/neomail/neomail.py, BUILDER)
	const BUILDER = "signature_builder";

	/*
	 * Whether an address asks the signature builder (`?signature_builder=1`), and the address without it: {asked, rest}.
	 */
	function builderAsked(search) {
		const query = new URLSearchParams(search || "");
		const asked = query.has(BUILDER);
		query.delete(BUILDER);
		const rest = query.toString();
		return { asked, rest: rest ? "?" + rest : "" };
	}

	/*
	 * Open the signature builder (signature_builder.js, loaded at its first use) in the desk page `win` shows: the desk's
	 * window only, a page of the desk (frappe.ui.Dialog). `options` go to the builder (its tab, a template to show).
	 */
	function openBuilder(win, options) {
		const f = win.frappe;
		if (!f || !f.require) return;
		f.require("/assets/frappe_webmail/js/signature_builder.js", () => {
			win.frappe_webmail.signature_builder.load_and_open(options || {});
		});
	}

	/*
	 * Where an address of the webmail's desk page leads where NeoMail is in the desk: /app/neomail with what the address
	 * asked (a message, a folder, a new message); null for what only the webmail does (WEBMAIL_ONLY). Kept the same as
	 * the server's own (page/neomail/neomail.py, neomail_address).
	 */
	function deskAddress(search) {
		const query = new URLSearchParams(search || "");
		if (WEBMAIL_ONLY.some((key) => query.has(key))) return null;
		// The signature builder opens on either page (signature_builder.js)
		if (query.has(BUILDER)) return "/app/neomail?" + BUILDER + "=1";
		const kept = new URLSearchParams();
		if (query.has("compose")) {
			kept.set("compose", "1");
		} else {
			for (const key of ["account", "folder", "uid", "email"]) {
				const value = (query.get(key) || "").trim();
				if (value) kept.set(key, value);
			}
		}
		const rest = kept.toString();
		return "/app/neomail" + (rest ? "?" + rest : "");
	}

	/*
	 * What asks NeoMail in `frame` to do something (`mailcraft:command`): `send(name, params)` posts it to the frame's
	 * window on the page's own origin, each with the next id, and gives that id (null while the frame has no window).
	 */
	function commander(win, frame) {
		let last = 0;
		return function send(name, params) {
			if (!frame.contentWindow) return null;
			last += 1;
			frame.contentWindow.postMessage(
				{ type: "mailcraft:command", id: last, name, params: params || {} },
				win.location.origin
			);
			return last;
		};
	}

	return {
		install,
		listen,
		frameHeight,
		followDeskTheme,
		folderActions,
		navSections,
		viewDock,
		badgeOf,
		synk: SYNK,
		synkBadge,
		synkCountMoved,
		synkChannels,
		shareOf,
		shareChoices,
		chatOf,
		synkRoute,
		attachmentOf,
		fileLabel,
		editorOf,
		sizeLabel,
		driveUrl,
		scanUrl,
		followChoice,
		intentKeys: INTENT_KEYS,
		intentOf,
		knowsFolder,
		withoutIntent,
		mailboxOfEmail,
		deskAddress,
		builderAsked,
		openBuilder,
		commander,
		refusedAsStale,
	};
})();
