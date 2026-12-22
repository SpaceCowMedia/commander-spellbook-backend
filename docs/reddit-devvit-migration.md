# Moving the Reddit bot to the Developer Platform

Reddit is closing the public Data API, which the Python Reddit bot in
[`bot/reddit/`](https://github.com/SpaceCowMedia/commander-spellbook-backend/tree/master/bot/reddit)
runs on. Its replacement is a [Devvit](https://developers.reddit.com/docs/) app in
[`bot/reddit-devvit/`](https://github.com/SpaceCowMedia/commander-spellbook-backend/tree/master/bot/reddit-devvit).
This page records what is done, what is left, and everything learned so far, so that the move can
be finished later without redoing the research.

## Timeline

From Reddit's announcement *Moving Data API Apps to the Developer Platform: migration dates and
next steps* (r/redditdev):

| Date | What happens |
|------|--------------|
| 31 October 2026 | New requests for public API access are no longer accepted. |
| 30 November 2026 | Registration closes for the migration bounty program ($1,000 for eligible apps that migrate). |
| 12 January 2027 | API access starts to close for apps and users that have **not** registered or responded to Reddit's outreach. |
| 23 February 2027 | Reddit shares another progress update. |
| March 2027 | Public API access closes for **all** remaining apps, registered or not. |

**The new app must be live before March 2027.** After that the Python bot stops working.

## Status

As of 11 December 2026:

- [x] The Python bot is registered as **SpellbookBot** through the
  [app registration form](https://developers.reddit.com/app-registration), which enrolls it in the
  App Migration Program. Reddit labeled its account as automated and lifted its restrictions, and
  it keeps Data API access until March 2027.
- [x] The Devvit port is written: same replies, tests ported from the Python suite, built and
  tested in CI, gating releases.
- [x] It answers mentions of the bot anywhere on Reddit (pending Reddit granting the trigger, see
  below).
- [x] Uploaded on 11 December 2026 as [commander-spellbook](https://developers.reddit.com/apps/commander-spellbook),
  owned by a maintainer's personal account, with the playtest subreddit r/commander_spellb_dev2.
- [x] Fetch domain requested by the upload: pending.
- [x] Mention trigger requested through the Beta Feature Request form, which also gave Reddit the
  app's link.
- [x] r/Devvit modmail sent about the fetch domain and the username move.
- [ ] [Terms of Use](https://commanderspellbook.com/terms/) and the Bots section of the
  [Privacy Policy](https://commanderspellbook.com/privacy-policy/#bots) written in the website
  repository; to deploy, then save in the app details form.
- [ ] Never run on Reddit yet: the playtest waits for the fetch domain.
- [x] [Continuous delivery](#continuous-delivery) jobs in CI and the `reddit-devvit` GitHub
  environment.
- [ ] The `DEVVIT_AUTH_TOKEN` secret of that environment.

The answers given in the registration form are at the [end of this page](#answers-already-given).

## The new app

A Devvit Web app is a Node.js server that Reddit runs on its own infrastructure, in every community
that installs it. Reddit POSTs each event declared in
[`devvit.json`](https://github.com/SpaceCowMedia/commander-spellbook-backend/tree/master/bot/reddit-devvit/devvit.json)
to it, one event per request. The [app's README](https://github.com/SpaceCowMedia/commander-spellbook-backend/tree/master/bot/reddit-devvit/README.md)
describes it for Reddit's reviewers and for moderators, and has the development commands.

| Python bot | Devvit app |
|------------|------------|
| `subreddit.stream.submissions()` over three subreddits | `onPostCreate` trigger, in each community that installed the app |
| `subreddit.stream.comments()` over three subreddits | `onCommentCreate` trigger, same |
| — | `onMentionInCommentCreate`: comments mentioning the bot **anywhere** on Reddit |
| Kubernetes CronJob at 08:05 Pacific running `--daily` | Scheduled task `daily-combo`, cron `5 16 * * *` |
| Daily post hard-coded to r/CommanderSpellbook | Installation setting **Post the Combo of the Day**, off by default |
| `requests` through the generated Python client | `fetch` through [`@space-cow-media/spellbook-client`](https://www.npmjs.com/package/@space-cow-media/spellbook-client), allow-listed domain |
| Posts as u/SpellbookBot, logged in with a password | Posts as the app account, whose username is the app's `name` |
| Runs on our cluster | Runs on Reddit, free |

Behaviour that differs from the Python bot, on purpose:

- **The daily post is opt-in per community.** A Devvit app runs everywhere it is installed, so the
  post can no longer be tied to one subreddit in code. Turn the setting on in r/CommanderSpellbook
  after installing.
- **Answered posts and comments are remembered for a week** in Redis, because Reddit may deliver
  the same event more than once. The daily post is also limited to one per community per day.
- **Mentions are answered everywhere**, but only when the comment holds a `{{search}}` or is a
  "thanks"/"good bot" in reply to the bot. Mentions in posts are not delivered by Reddit.
- **The app is named `commander-spellbook`**, because u/SpellbookBot is taken by the Python bot.
  See [the username move](#5-move-the-username).

## What is left to do

Steps are in order; each says why it comes where it does.

### 1. Upload the app

*Done on 11 December 2026.*

Uploading creates the app on Reddit, files the fetch domain request, and gives the app its
address, which several forms ask for. It does not make the app public.

```sh
cd bot/reddit-devvit
npm ci
npx devvit login     # use the Reddit account that submitted the registration form
npx devvit upload
```

- Log in with the account that registered SpellbookBot, so that Reddit can tie the registration to
  the new app. *(Assumption: nothing says this is required, but it cannot hurt.)* That account owns
  the app: only it can upload, playtest and publish.
- The first upload does not find the app, so it opens the app creation wizard on
  developers.reddit.com, where the name is chosen; the name picked there replaces `name` in
  `devvit.json`. The wizard also changes the project as if it were a new one: it runs `git init` in
  `bot/reddit-devvit/` (it only looks for a `.git` folder there), rewrites `package.json` (name,
  version `0.0.0`, license `BSD-3-Clause`), runs `npm i`, and leaves an empty `.env`. Delete the
  `.git` folder and the `.env`, and restore `package.json` and `package-lock.json`; keep `name`.
- Then the upload creates a private playtest subreddit and records it in `devvit.json` under
  `dev.subreddit`.
- Reddit's servers can time out (`503 first byte timeout`) after the app is created: upload again.
- If the upload refuses `onMentionInCommentCreate` because the trigger is not granted yet, remove
  that line from `devvit.json`, upload, and put it back once access is granted.
- An uploaded but unpublished app can only be installed in subreddits with fewer than 200
  subscribers.

The follow-up form that asks for the *Developer Platform App Link* is the Beta Feature Request
form of [step 4](#4-ask-for-the-mention-trigger).

### 2. Add Terms and a Privacy Policy

Any app that uses `fetch` must have links to Terms and Conditions and a Privacy Policy saved in the
app details form, on the app's page. Without them the app cannot be published.

The website's pages cover the bots, all of them: the
[Terms of Use](https://commanderspellbook.com/terms/) and the Bots section of the
[Privacy Policy](https://commanderspellbook.com/privacy-policy/#bots). Keep the Bots section true
when a bot changes what it reads, sends or keeps.

### 3. Ask for the fetch domain

Every reply needs `backend.commanderspellbook.com`. **Until Reddit approves it, every search the
app runs fails** and replies "Failed to fetch results", in playtests too, so ask early.

What the rules say:

- The upload submitted the request already, from `permissions.http.domains` in `devvit.json`. Most
  are reviewed in 1–2 business days.
- Reddit approves "APIs that provide data or specific services" that have a **publicly documented
  and publicly accessible API**, and does **not** approve "personal domains". Ours is the first
  kind: it is public, needs no key, and is documented at
  <https://backend.commanderspellbook.com/schema/swagger/>.
- Migration Program participants can get exemptions: message r/Devvit with the Data API app being
  migrated and the domains needed.
- The README must have a *Fetch Domains* section listing each domain and why. The app's README has
  it.
- Approved domains are listed on
  `https://developers.reddit.com/apps/commander-spellbook/developer-settings`.

Send this to [r/Devvit modmail](https://www.reddit.com/message/compose?to=r/Devvit), adjusting the
app name if the upload gave another:

> **Subject:** Fetch domain for a Data API migration (SpellbookBot)
>
> Hi! We are moving our Data API bot to Devvit under the App Migration Program.
>
> - Data API app: SpellbookBot (registered), running as u/SpellbookBot
> - Devvit app: commander-spellbook (https://developers.reddit.com/apps/commander-spellbook)
> - Domain requested: backend.commanderspellbook.com
>
> This is the public REST API of Commander Spellbook (commanderspellbook.com), a free, open-source,
> community-run database of Magic: The Gathering combos. It needs no authentication and is
> documented at https://backend.commanderspellbook.com/schema/swagger/. Our source code is at
> https://github.com/SpaceCowMedia/commander-spellbook-backend.
>
> The app calls it only to run the combo searches users write between {{double braces}} and to read
> the combo of the day. The only Reddit data sent is the search text itself. The app's README has a
> Fetch Domains section with the same details.
>
> Two more requests while we are at it:
>
> 1. We have asked for the app mention trigger, because the bot serves r/mtg and r/CompetitiveEDH,
>    which we don't moderate.
> 2. Once the port is submitted, we'd like to move the u/SpellbookBot username to the new app, so
>    that users keep talking to the bot they know.
>
> Thanks!

If nothing moves in a week, ask in the **#data-api-app-migration** channel of the
[Devvit Discord](https://developers.reddit.com/discord).

### 4. Ask for the mention trigger

Without it the app only works in communities that install it, and today the bot also serves
r/mtg and r/CompetitiveEDH, which we don't moderate.

- The trigger is limited-access. Request it through the
  [App Migration Program Beta Feature Request form](https://forms.gle/jVNPNwmUFPCRuEvy8), the one
  the trigger's own page links too. It asks for the owner's username, the app's link, whether the
  app is in the Migration Program, the Data API bot's username (`SpellbookBot`), whether the bot
  replies when summoned and how, and whether it needs external endpoints (no).
- Text to reuse in the form:

  > SpellbookBot answers Magic: The Gathering combo searches written as {{query}} with results from
  > Commander Spellbook. On the Data API it served r/CommanderSpellbook, r/mtg and r/CompetitiveEDH;
  > we only moderate the first. With the mention trigger, users anywhere can write
  > "u/SpellbookBot {{query}}" and get an answer, without other communities having to install the
  > app. The bot answers a mention only when it holds a search or thanks the bot, never posts
  > unprompted, and takes no moderation actions.

- After access is granted, mentions from other subreddits are only delivered to a version that is
  **published and approved**, and **installed to the app's profile**: on the app's page, under
  *Profile installation*. During a playtest, only mentions inside the playtest subreddit arrive.

### 5. Move the username

The app's `name` is also the username of the account it posts as. u/SpellbookBot belongs to the
Python bot, so the app is named `commander-spellbook`. Reddit's migration guide: *"If you
want to keep the old app name, use a placeholder Devvit app name during migration. Once you submit
your port to Reddit, you will have the opportunity to move your Data API app username to your new
Devvit account."* It also says to plan app-name moves with the Devvit team on Discord.

Ask Reddit, before the move, whether the Python bot keeps working until it happens, and when
exactly it stops: the switch-over in step 8 depends on it.

Once the username moves, the mention example in the app's README (`u/SpellbookBot`) becomes true;
until then, mentions only work as `u/commander-spellbook`.

### 6. Playtest

Needs the domain from step 3. The upload created the playtest subreddit r/commander_spellb_dev2,
which `devvit.json` names, so the commands need no subreddit.

```sh
npx devvit playtest   # installs the app there, reloads it on every change
npx devvit logs       # in another terminal, if the playtest does not show logs
```

Check, in the test subreddit:

- [ ] A post with `{{Thassa's Oracle}}` in the title or text gets a reply with combos and links.
- [ ] A comment with `{{Thassa's Oracle}}` gets a reply; one with two searches gets one reply.
- [ ] A comment without curly braces gets no reply.
- [ ] "good bot" and "thanks" in reply to the bot get an answer; "good bot" to that answer gets 👍.
- [ ] A comment mentioning the app account with a `{{search}}` gets **one** reply, not two
  (this checks the cross-community storage, see [assumptions](#assumptions-to-check)).
- [ ] With *Post the Combo of the Day* on in the installation settings, the daily post appears.
  To test it without waiting, temporarily set the cron in `devvit.json` a few minutes ahead (and
  note at what UTC time it fires); restore `5 16 * * *` afterwards.

### 7. Publish

CI publishes: the first release after this pull request is merged publishes the app, see
[continuous delivery](#continuous-delivery). So merge it only once the playtest passes.

Publishing sends the code and README for review, which takes about a week. Every later change must
be published and reviewed again (small changes get a lighter review). The README already follows
Reddit's rules: overview for non-developers, setup instructions, *Fetch Domains* section.

### 8. Install and switch over

Order matters, to avoid answering twice or posting the combo of the day twice.

1. Install the approved version to the app's profile (for mentions, step 4).
2. Install it in r/CommanderSpellbook: from the App Directory, or `npx devvit install CommanderSpellbook`.
3. **In the same sitting**, stop the Python bot in production, see [retiring the Python bot](#9-retire-the-python-bot).
4. Turn on *Post the Combo of the Day* in the app's settings for r/CommanderSpellbook, only after
   the Python CronJob is gone.
5. Tell r/mtg and r/CompetitiveEDH. With mentions they need to do nothing; if they install the app,
   plain `{{searches}}` work there too, without a mention. Suggested modmail:

   > Hi! The Commander Spellbook bot, which answered {{combo searches}} here, has moved to Reddit's
   > Developer Platform because Reddit is closing the API it used. It keeps working here when
   > mentioned: "u/SpellbookBot {{Thassa's Oracle}}". If you'd like it to answer plain {{searches}}
   > again, you can install it from the App Directory: [link]. It never posts unprompted and takes no
   > moderation actions. Thanks for having it around!

### 9. Retire the Python bot

`kubectl apply -k` does not delete what is removed from the manifests, so stopping the bot takes a
cluster command as well as a code change.

On the cluster:

```sh
kubectl delete namespace spellbook-reddit-bot-prod   # Deployment, CronJob, service account, reddit-bot-secrets
```

In this repository, in one pull request:

- [ ] `kubernetes/deploy/prod/kustomization.yaml`: remove `../../reddit-bot` and `../../reddit-bot/jobs`.
- [ ] Delete `kubernetes/reddit-bot/`.
- [ ] `.github/workflows/ci.yml`: remove the `bot-reddit` job; in `integration-test`, `release` and
  the deploy job remove it from `needs`, its image artifact download and `docker load`, the
  *Push Reddit bot image to Amazon ECR* step, and `spellbook-reddit-bot` with its namespace branch
  in *Rollout pods*.
- [ ] `docker-compose.yml` and `docker-compose.prod.yml`: remove the `reddit-bot` service.
- [ ] `.github/dependabot.yml`: remove `bot/reddit/` from the uv and docker entries.
- [ ] `.pre-commit-config.yaml`: remove the `uv-lock-bot-reddit` hook.
- [ ] `.vscode/launch.json`: remove *Launch Reddit Bot* and *Launch Reddit Bot Daily Tasks*.
- [ ] Delete `bot/reddit/`.
- [ ] Docs: `docs/index.md`, `docs/architecture.md`, `docs/uv.md`; and the "keep in sync with the
  Python bot" notes in `bot/reddit-devvit/README.md`, `src/spellbook.ts` and `src/bot.ts`.
- [ ] Mark this page as done, or delete it.

Outside the repository:

- [ ] AWS: the ECR repository `spellbook-prod-reddit-ecr`.
- [ ] GitHub secret `AWS_REDDIT_ECR_REPO_NAME`.
- [ ] The Data API "script" app on the bot account's <https://www.reddit.com/prefs/apps>, if it is
  still there after the username move.

## Continuous delivery

Two jobs of the CI/CD workflow deliver the app, after its checks pass. Both run in the
`reddit-devvit` GitHub environment, which only master and release tags (`v*.*.*`) can use, and
which holds the `DEVVIT_AUTH_TOKEN` secret.

- **`bot-reddit-devvit-playtest`**, on every push to master that changes `bot/reddit-devvit/`:
  `devvit upload` makes a private version and `devvit install` puts it in the playtest subreddit
  `devvit.json` names, without review. Its version is the last release before the commit with a
  fourth number from the run, like `7.6.3.451301`: Devvit orders it after `7.6.3` and before
  `7.6.4`, the release that will ship it.
- **`bot-reddit-devvit-publish`**, after the `release` job of a release that is not a prerelease,
  when `bot/reddit-devvit/` changed since the previous release: `devvit publish --public` with the
  release version, like `7.6.4`, which sends it to Reddit's review and lists it publicly in the App
  Directory once approved. Releases that do not change the bot publish nothing, so that each
  review is worth it.

Dependabot bumps `devvit` and `@devvit/web` together, in one pull request, merged automatically
when every bump in it is a patch. It leaves `@space-cow-media/spellbook-client` alone: it is
published with every release, and each bump would send the bot to review. Bump it by hand when the
bot needs a newer API.

### The CI token

Devvit has no CI credential: the CLI reads the JSON it saves after `devvit login` from
`DEVVIT_AUTH_TOKEN`, a refresh token of the account that owns the app. Each login has its own
refresh token, and `devvit logout` revokes the current one, so CI gets a login of its own, made in
a separate home folder, that no machine ever logs out of. In Git Bash, from `bot/reddit-devvit/`:

```sh
CI_HOME=~/devvit-ci
mkdir "$CI_HOME"
HOME="$CI_HOME" USERPROFILE="$CI_HOME" npx devvit login   # in the browser, the app owner's account
gh secret set DEVVIT_AUTH_TOKEN --env reddit-devvit --repo SpaceCowMedia/commander-spellbook-backend < "$CI_HOME/.devvit/token"
rm -rf "$CI_HOME"
```

`CI_HOME` holds the path once: in `HOME=~/a USERPROFILE=~/a`, the second `~` already reads the
new `HOME`. If the jobs fail to log in, the token expired or was revoked: run these again.

## What we learned about Devvit

Sources: the [Devvit docs](https://developers.reddit.com/docs/) (their source is
[reddit/devvit-docs](https://github.com/reddit/devvit-docs), handy when the site is unreachable)
and the type definitions of `@devvit/web` 0.15.6. Pages worth rereading: the
[Data API migration guide](https://developers.reddit.com/docs/guides/migrate/public-api),
[PRAW to Devvit](https://developers.reddit.com/docs/guides/migrate/public-api/basics),
[triggers](https://developers.reddit.com/docs/capabilities/server/trigger-events),
[app mention triggers](https://developers.reddit.com/docs/capabilities/server/global-triggers),
[HTTP fetch](https://developers.reddit.com/docs/capabilities/server/http-fetch) and its
[policy](https://developers.reddit.com/docs/capabilities/server/http-fetch-policy).

**Hosting**

- No long-running process: each request must finish within 30 seconds, and so must each `fetch`.
- The server is a plain Node.js HTTP server (`createServer` and `getServerPort` from
  `@devvit/web/server`), bundled into one CommonJS file (`dist/server/index.cjs`). No `fs`, no
  native packages.
- The request context (`context.subredditName`, …) comes from `devvit-*` headers Reddit adds; the
  server crashes on a request without them, which is why it cannot be run as-is outside Reddit.

**Installations**

- An app only sees the communities that installed it. Installing takes a moderator of that
  community. Redis is separate per installation.
- `redis.global`, shared by every installation, exists in the SDK but is undocumented apart from a
  mention in the testing guide.
- Settings are per installation (`settings.subreddit` in `devvit.json`) or global.
- The app account's profile picture is `marketingAssets.icon` in `devvit.json`
  (`assets/icon.png`: the infinity gear of the website's logo on its gradient, a 1024 × 1024 PNG under 500 KB). It shows
  once a version holding it is published and approved. Display name, description, NSFW flag, Terms
  and Privacy Policy are set in the app's developer settings instead.
- Scheduled tasks with a `cron` in `devvit.json` run in every installation and are rescheduled on
  install and upgrade.

**Triggers**

- An event can be delivered more than once and in any order: side effects must be idempotent.
- `onPostCreate` and `onCommentCreate` wait for Reddit's safety checks; `onPostSubmit` and
  `onCommentSubmit` do not. The app uses the former, so it never answers content Reddit removes on
  arrival.
- Payload objects can be missing, and deleted content can be redacted.
- `onMentionInCommentCreate` is the only global trigger: limited-access, comments only, needs a
  published and approved version installed to the app's profile.

**Reddit API**

- Posts and comments are made by the app account unless `runAs: 'USER'`. Apps cannot vote.
- IDs are full names: `t1_` comments, `t3_` posts.

**HTTP fetch**

- HTTPS only, exact host names, no wildcards. Each domain must be requested, even globally allowed
  ones. `api.scryfall.com` is globally allowed, should the app ever need card data from it.
- Requests are reviewed on upload or playtest. Personal domains are not approved; public documented
  APIs are; Migration Program participants can get exemptions through r/Devvit.
- Apps using fetch must link Terms and a Privacy Policy.

**Review**

- Publishing sends the source and README to review, about a week. The README must explain the app
  to non-developers, how to set it up, and list fetch domains.
- Help: #data-api-app-migration on the [Devvit Discord](https://developers.reddit.com/discord), or
  [r/Devvit modmail](https://www.reddit.com/message/compose?to=r/Devvit). Include what the app
  does, the communities it serves, the Data API features it used, and known blockers.

## Assumptions to check

None of these could be verified without running on Reddit.

| Assumption | Where | If wrong |
|------------|-------|----------|
| `redis.global` works for apps like ours. | `claim()` in `src/index.ts` | It falls back to per-installation storage, logging a warning, and a mention inside an installed community may be answered twice. The playtest checks it. |
| The `devvit.json` cron runs in UTC, so 16:05 is 08:05 Pacific in winter, 09:05 in summer. | `scheduler.tasks.daily-combo` | Change the cron. The playtest shows it. |
| The app account's name is what `reddit.getAppUser()` returns, so the bot recognises its own replies. | `botUsername()` in `src/index.ts` | It falls back to the app slug, which is wrong after the username move, and the bot could answer itself. Check the logs of the first playtest. |

## Answers already given

For reference, in case Reddit follows up.

**Registration form** (submitted 29 November 2026, app name *SpellbookBot*; summarised from the drafts, the submitted wording may differ slightly):

- *What does your app do?* — the combo lookup on `{{query}}` in r/CommanderSpellbook, r/mtg and
  r/CompetitiveEDH, the replies to "thanks" and "good bot", and the daily Combo of the Day post in
  r/CommanderSpellbook; no voting, messages, moderation, or user data.
- *App public repo URL* — <https://github.com/SpaceCowMedia/commander-spellbook-backend/tree/master/bot/reddit>
- *Manual actions on the account* — none in normal operation; occasional profile updates, and
  deleting a wrong reply or one a user asked to remove.
- *Tried porting?* — No.
- *What's preventing porting?* — the bot serves subreddits we don't moderate (r/mtg,
  r/CompetitiveEDH) and Devvit apps only run where installed; every reply needs our own API, so
  `backend.commanderspellbook.com` needs fetch approval; it is a full rewrite from Python, shared
  with our Discord and Telegram bots, for a small volunteer team. We asked to keep Data API access
  until the port is live and installed.

**Beta Feature Request form** (submitted 11 December 2026): the app's link
<https://developers.reddit.com/apps/commander-spellbook>, *Yes* to the App Migration Program, Data
API bot `SpellbookBot`, *Yes* to replying when summoned, with the description in
[step 4](#4-ask-for-the-mention-trigger), and *No* to external endpoints.

**r/Devvit modmail** (sent 11 December 2026): the message in [step 3](#3-ask-for-the-fetch-domain),
also asking whether the Python bot keeps working until the username moves.
