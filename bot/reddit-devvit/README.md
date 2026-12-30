# Commander Spellbook bot

Finds [Commander Spellbook](https://commanderspellbook.com) combos for your community, without
leaving Reddit. Commander Spellbook is a free, open-source, community-run database of
Magic: The Gathering combos for the Commander format.

This app is the Reddit Developer Platform version of the existing Commander Spellbook Reddit bot
(registered in the App Migration Program as *SpellbookBot*), which ran on the Data API.

## What it does

- **Combo search on request.** When a post or a comment holds a search in double curly braces,
  such as `{{Thassa's Oracle}}`, the app replies with the most popular matching combos and a link
  to all the results. A search uses the same syntax as the search bar of commanderspellbook.com,
  so `{{"Dramatic Reversal" "Isochron Scepter"}}` works too. Several searches in the same text
  get one reply.
- **Combo search anywhere on Reddit.** In a community that has not installed the app, mention it
  in a comment together with the search: `u/SpellbookBot {{Thassa's Oracle}}`. A mention without
  a search in curly braces gets no reply.
- **Small talk.** A "thanks" or "good bot" in reply to the app gets a short answer.
- **Combo of the Day** *(off by default)*. Once a day, the app posts a link to the featured combo
  of commanderspellbook.com and comments it with the combo's cards and results.

The app never posts without being asked, except for the Combo of the Day where moderators turned
it on. It does not vote, send messages, or take moderation actions.

## For moderators

Install the app in your community and it starts answering `{{searches}}` right away: there is
nothing to configure.

The only setting is **Post the Combo of the Day**, in the app's installation settings. It is off
by default; turn it on to get the daily post, at 16:05 UTC.

## Fetch Domains

The following domain is requested for this app:

- `backend.commanderspellbook.com` - the public REST API of Commander Spellbook, a free,
  open-source database of Magic: The Gathering combos. It is documented at
  <https://backend.commanderspellbook.com/schema/swagger/> (OpenAPI schema at
  <https://backend.commanderspellbook.com/schema/>), needs no key, and has a public client library,
  [`@space-cow-media/spellbook-client`](https://www.npmjs.com/package/@space-cow-media/spellbook-client),
  which this app uses. The app only makes read-only `GET` requests to three endpoints:
  - `/variants/?q=…`, to run a combo search a user wrote between double curly braces;
  - `/variants/{id}/`, to read the combo of the day;
  - `/properties/combo_of_the_day/`, to find which combo that is.

  The only Reddit data sent is the search text between the curly braces: no usernames, IDs, post
  or comment text.

## Data and privacy

The app stores the IDs of the posts and comments it answered, for a week, so that it never
answers twice. It stores nothing else, and nothing about users.

## Development

The app is a [Devvit Web](https://developers.reddit.com/docs/capabilities/devvit-web/devvit_web_overview)
server with no client: Reddit POSTs the triggers and the scheduled task declared in
[`devvit.json`](devvit.json) to it.

| Path | What lives here |
|------|-----------------|
| `src/spellbook.ts` | Backend lookups and the Markdown of the replies. Counterpart of `common/bot_utils.py`. |
| `src/bot.ts` | What the bot does on Reddit, free of the Devvit runtime so that it can be tested. Counterpart of `bot/reddit/spellbook_reddit.py`. |
| `src/index.ts` | The server: routes each Devvit request to `bot.ts`. |
| `test/` | Tests against a fake backend and a fake Reddit client. |

The backend is reached through the published
[`@space-cow-media/spellbook-client`](https://www.npmjs.com/package/@space-cow-media/spellbook-client).

```sh
npm ci
npm run check   # type check
npm test
npm run build   # bundles the server into dist/server/index.cjs
```

The steps left to bring the app live, and what we learned about Devvit along the way, are in
[Moving the Reddit bot to the Developer Platform](../../docs/reddit-devvit-migration.md).

To try the app on Reddit, log in with `npx devvit login`, then run `npx devvit playtest <subreddit>`
with a test subreddit you moderate: it installs the app there and reloads it on every change.
`npx devvit upload` and `npx devvit publish` release it.

Answering mentions outside the communities that installed the app relies on the
`onMentionInCommentCreate` trigger, which Reddit grants on request: see
[App Mention Triggers](https://developers.reddit.com/docs/capabilities/server/global-triggers).
Once a version with it is approved, install that version to the app's profile from the app's
settings page.

Until the Python bot in `bot/reddit/` is retired, the two must behave the same: port any change
to the replies to both.
