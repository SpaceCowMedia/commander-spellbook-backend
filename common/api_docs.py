from django.urls import reverse_lazy
from django.utils.functional import lazy
from constants import BULK_VARIANTS_URL, BULK_VARIANTS_GZIP_URL, TERMS_URL

# The settings import this module before any route exists, so the paths are resolved only when a text is rendered.
# Same as Django's format_lazy, but typed as the str that docstrings require.
lazy_format = lazy(str.format, str)

TYPESCRIPT_CLIENT_URL = 'https://www.npmjs.com/package/@space-cow-media/spellbook-client'
USER_AGENT_REFERENCE_URL = 'https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/User-Agent#library_and_net_tool_ua_strings'

BULK_DATA_SECTION = lazy_format(
    '''## Bulk data

Please do not use this API to export the whole dataset: consuming hundreds of result pages every
time costs you time and us a ton of resources. Every variant, together with the variant aliases, is
published as a single JSON document, refreshed periodically:

* [{gzip_url}]({gzip_url}) — gzipped, prefer this one
* [{url}]({url}) — uncompressed

The document holds the `timestamp` it was built at, the `version` that built it, and the `variants`
and `aliases` arrays, whose items have the very same shape as the `{variants}/` and
`{variant_aliases}/` responses. Fetch it on a schedule of your own and read it locally.''',
    gzip_url=BULK_VARIANTS_GZIP_URL,
    url=BULK_VARIANTS_URL,
    variants=reverse_lazy('variants-list'),
    variant_aliases=reverse_lazy('variant-aliases-list'),
)

USAGE_SECTION = f'''## Using this API

Make sparse, unauthenticated requests, with the general guideline of a few HTTP calls per user
interaction with your tool.

* Name your service, optionally with a version, in the [User-Agent]({USER_AGENT_REFERENCE_URL}) header.
* You may be rate limited: 80 requests per minute should be a safe rate, and clients should always
  handle `429 Too Many Requests` responses.
* Responses use camelCase keys.
* A TypeScript client is published on npm as [`@space-cow-media/spellbook-client`]({TYPESCRIPT_CLIENT_URL}).'''

REUSE_SECTION = lazy_format(
    '''## Reusing the data

You may use our [combo data]({terms}#combo-data), served by the list and detail endpoints and the bulk
data, and the [results of our tools]({terms}#tool-results), `{find_my_combos}` and `{estimate_bracket}`, in
free and paid products alike. Each has its own conditions in the [Terms of Use]({terms}), and both require
crediting us.''',
    terms=TERMS_URL,
    find_my_combos=reverse_lazy('find-my-combos'),
    estimate_bracket=reverse_lazy('estimate-bracket'),
)

API_DESCRIPTION = lazy_format(
    '''API for Commander Spellbook, the combo database engine for Magic: The Gathering.

{bulk_data}

{usage}

{reuse}''',
    bulk_data=BULK_DATA_SECTION,
    usage=USAGE_SECTION,
    reuse=REUSE_SECTION,
)

API_ROOT_DESCRIPTION = lazy_format(
    '''The Commander Spellbook API, the combo database engine for Magic: The Gathering.

Every endpoint is documented in the [OpenAPI schema]({schema}), browsable as
[Swagger]({swagger}) or [ReDoc]({redoc}).

{usage}

{reuse}''',
    schema=reverse_lazy('schema'),
    swagger=reverse_lazy('swagger'),
    redoc=reverse_lazy('redoc'),
    usage=USAGE_SECTION,
    reuse=REUSE_SECTION,
)

VARIANTS_DESCRIPTION = lazy_format(
    '''The combo variants the engine generated, searchable with the same query language the website uses.

{bulk_data}

{reuse}''',
    bulk_data=BULK_DATA_SECTION,
    reuse=REUSE_SECTION,
)

FIND_MY_COMBOS_DESCRIPTION = lazy_format(
    '''The combos a decklist has every card of, those it misses one card of, and those it could have by
changing its commanders or colors.

{reuse}''',
    reuse=REUSE_SECTION,
)

ESTIMATE_BRACKET_DESCRIPTION = lazy_format(
    '''An estimate of the Commander bracket of a decklist, with the reasons behind it.

{reuse}''',
    reuse=REUSE_SECTION,
)

SALT_VOTES_DESCRIPTION = '''Votes on how salty a combo is, that is how unfun it is to play against, from 0 (not at all) to 4 (the most).

Voting requires logging in. Each user has a single vote per variant, addressed by the variant id: `PUT` casts or changes it,
`DELETE` retracts it, and nobody but its author can read it. A vote comes back with the live average and count of the recent
votes on its variant.

Only the votes cast or changed in the last year are recent. Every variant shows the average of its recent votes as `salt`,
once they are at least five, and their number as `saltVoteCount`, both refreshed every couple of hours: order the variants by
`salt`, or search them with terms like `salt>2.5`, to find the saltiest combos.

`queue` serves variants to vote on, drawn at random with a preference for popular ones still short of a hundred recent votes,
leaving out those the user already voted on recently.'''
