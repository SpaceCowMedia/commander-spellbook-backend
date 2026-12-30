---
name: release-announcement
description: Write the Commander Spellbook Backend release announcement (changelog, release notes) for the changes since a given version. Use whenever a release announcement, changelog or release notes are asked for.
---

# Release announcement

The announcement is published verbatim, so the heading hierarchy and the two-space bullet indentation must match this skeleton exactly (`<>` wraps a replacement):

```markdown
# Commander Spellbook Backend <new version>
## Terms of Use
@everyone The [Terms of Use](https://commanderspellbook.com/terms/) have changed:
  * Changed ...
## API Changelog
### Breaking Changes
  * Removed ...
### Other Changes
  * Added ...
## Search Engine Changelog
## Editor Dashboard Changelog
  * Added ...
  * Changed ...
```

- Fill `<new version>` with the release version.
- Drop any heading with no entries under it.
- Keep bullets as `  * <verb> ...` (Added / Changed / Removed / Fixed).
- The `###` subheadings only separate breaking changes from the rest: when a section has no breaking changes, drop `### Other Changes` too and list its bullets straight under the `##` heading.

## Terms of Use changes

Every change to the Terms of Use since the old version is announced, however small, in the `## Terms of Use` section at the top, whose first line tags `@everyone`. Without a change, drop the whole section: nothing else in the announcement tags everyone.

- The Terms live in the [site repository](https://github.com/SpaceCowMedia/commander-spellbook-site), at `src/pages/terms.tsx`, so this repository's history does not show their changes. In an up-to-date checkout of the site, find them by the date they were merged, then read their diffs:

  ```bash
  git fetch origin
  git log -p --first-parent --since="<commit date of v<old>>" origin/main -- src/pages/terms.tsx
  ```

- Say in each bullet what people may now do, may no longer do or agree to, not how the text was edited.
- A change still in an open pull request is not in force: leave it out, and tell the user that it is pending.
- Keep `@everyone` out of any copy published on GitHub, where it would mention an account of that name.

## Which section a change belongs to

- Variant generation changes (what ends up in generated variant texts, replacements, names) are **Editor Dashboard** changes, not API changes.
- The API Changelog is for the API contract itself: endpoints, fields, serializer shape. Auxiliary pages served next to it, such as the DRF browsable API login page, go under a separate `## Other` section.
- Leave out changes invisible to most people, such as data migrations that only normalize existing values.

## Gathering the changes

- Release tags carry a `v` prefix (`v7.0.0`); `v7`, `v7.1` and `latest` are floating tags. The new version is the latest tag on HEAD, if there is one.
- List the commits with `git log --no-merges v<old>..HEAD` and read each commit's body and diff, not just its subject.
- Leave out dependency bumps, CI changes and test-only commits unless they change behaviour someone would notice.
