# Why AI and news kept looking switched off

30 December 2026. The credentials were never lost. Several separate settings each turned the
connections off, and the pages described them in different words. Paths are relative to the repository.

## What was wrong

1. **The demo launcher started every book offline.** It ran with an empty environment plus
   `KOSH_OFFLINE=1` and every provider flag at 0. Whatever was configured, that copy could only say
   "off", and "off" was reported without the reason.
2. **Hosted AI worked only somewhere else.** An approved session opened a different fictional book on a
   different port. The normal demo book never became the connected one, so a working session looked
   like a separate product.
3. **A stored key was invisible.** Private profiles with a valid key existed, but nothing remembered
   where. The status said "not configured" when it should have said "stored, needs your approval".
4. **News was never pointed at its token.** The token existed. `KOSH_MARKETAUX_PROFILE` and
   `KOSH_NEWS_ENABLED` were unset, and there was no dated account confirmation, which each check needs.
5. **"Local only" belonged to a browser and a book.** It was kept in the browser's storage under the
   book's id, so a reset book, another port or another browser forgot it.
6. **No sample holding can have news.** The sample funds are made up. Infosys is the only company with
   a checked listing, and the sample doesn't hold it. The page showed an empty list without saying so.

## What changed

`backend/kosh/connections.py` is now the only place that describes a connection. The chat, Settings,
the market brief and Research all show what it returns.

- **One private file** keeps where each credential folder is, plus the owner's choices. It is
  `.local/connections.json`, readable only by its owner, and `KOSH_CONNECTIONS` can move it. It never
  holds a key. It sits outside every book, so resetting a book can't touch it.
- **Order.** `KOSH_OFFLINE=1` turns both off, and "Local only" turns AI off. Otherwise the environment
  comes first and the saved file second. An unreadable file counts as "Local only" and news off.
- **Five things are kept apart:** a key exists, the owner allows the connection, a permission or a
  session is in force, what the provider last said, and whether this content may be sent.
- **A filled dot means it works now.** Not turned on, limits and pauses show a ring with the
  reason and the next step. A stored key alone is never shown as connected.
- **Nothing is checked on startup.** Reading the status never sends a request.
- **Permission is given once.** The first version asked for approval in a terminal for every hour of AI
  and every day of news, which kept looking like the old fault. Now the owner turns each on in Settings.
  A private `permission.json` beside the key holds it over restarts and resets, until it is withdrawn or
  the key changes. The limits didn't change, and only the fictional sample book can use the model.
- **A formal evaluation still asks every time.** It never reads that file. `scripts/live_demo.py connect`
  also remains, for one bounded hour on a private copy of a book.
- **News about a real company** is a separate section in Research. It can check Infosys, says that the
  book doesn't hold it, and keeps those headlines out of "News about what you hold".

## How it is tested

No provider is contacted by any of these.

| Risk | Test |
| --- | --- |
| Each state, its words and its order of precedence | `backend/tests/test_connections.py` |
| Refused key, no model access, limit, timeout, provider error, empty news | `test_connections.py`, with a fake network |
| Choices and permission kept over a restart and a reset | `test_connections.py`, `test_standing.py` |
| Everyday limits, pauses after errors, a changed key, another book, use by a formal session | `test_standing.py` |
| Nothing sent without the word "approve"; the copy is what's approved | `backend/tests/test_live_demo.py` |
| Chat and Settings agree; choices outlast the browser's storage | `frontend/product-tests/connection.spec.ts` |
| News about Infosys never mixes with the book or changes it | `connection.spec.ts` |

Two faults were found while testing this. A connection that worked but couldn't be used for the
person's own book kept its filled dot beside the word "Local". And the first version of `--book` linked
to the demo book from the session folder, which the approval check rightly refuses, so it now copies.

## What this doesn't prove

Every reply above came from a fake network. Whether the key, the model and the news token still work
today is only known after the owner turns them on and asks.
