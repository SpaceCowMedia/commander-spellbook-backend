# Commander Spellbook client

A TypeScript and JavaScript client for the REST API of [Commander Spellbook](https://commanderspellbook.com/),
the combo database for Magic: The Gathering. It is generated with
[OpenAPI Generator](https://openapi-generator.tech/) (`typescript-fetch`) from the
[OpenAPI schema](https://backend.commanderspellbook.com/schema/) of the
[backend](https://github.com/SpaceCowMedia/commander-spellbook-backend), and every backend release publishes a
version with the same number.

It runs anywhere `fetch` does: Node.js 18 or later, Deno, Bun and browsers. It has no dependencies and ships as
an ES module with its type declarations.

## Installation

```bash
npm install @space-cow-media/spellbook-client
```

## Quick start

```ts
import { Configuration, VariantsApi } from '@space-cow-media/spellbook-client';

const configuration = new Configuration({
    basePath: 'https://backend.commanderspellbook.com',
    headers: { 'User-Agent': 'my-deck-tool/1.0' },
});

const variants = new VariantsApi(configuration);
const page = await variants.variantsList({ q: 'card:"Thassa\'s Oracle" ci:ub', limit: 10 });
for (const variant of page.results) {
    const cards = variant.uses.map((use) => use.card.name).join(' + ');
    const results = variant.produces.map((produced) => produced.feature.name).join(', ');
    console.log(`${variant.id}: ${cards} => ${results}`);
}
```

Always set `basePath`: the generated default is `http://localhost`.

## How the client is organized

Each group of endpoints is a class that takes a `Configuration`. Its methods take a single object holding the
query, path and body parameters, and resolve to a typed model:

| Class | Endpoints | Methods |
|-------|-----------|---------|
| `VariantsApi` | `/variants/` | `variantsList`, `variantsRetrieve` |
| `VariantAliasesApi` | `/variant-aliases/` | `variantAliasesList`, `variantAliasesRetrieve` |
| `CardsApi` | `/cards/` | `cardsList`, `cardsRetrieve` |
| `FeaturesApi` | `/features/` | `featuresList`, `featuresRetrieve` |
| `TemplatesApi` | `/templates/` | `templatesList`, `templatesRetrieve` |
| `FindMyCombosApi` | `/find-my-combos` | `findMyCombosCreate`, `findMyCombosList` |
| `EstimateBracketApi` | `/estimate-bracket` | `estimateBracketCreate`, `estimateBracketRetrieve` |
| `ExplainQueryApi` | `/explain-query` | `explainQueryRetrieve` |
| `CardListFromUrlApi` | `/card-list-from-url` | `cardListFromUrlRetrieve` |
| `CardListFromTextApi` | `/card-list-from-text` | `cardListFromTextCreate` |
| `PropertiesApi` | `/properties/` | `propertiesList`, `propertiesRetrieve` |

The other classes (`SaltVotesApi`, `VariantSuggestionsApi`, `VariantUpdateSuggestionsApi`, `UsersApi` and
`TokenApi`) serve logged-in users of the site. Every model, such as `Variant`, `Card` or `DeckRequest`, is exported
as an interface, together with its `…FromJSON` and `…ToJSON` converters.

The [ReDoc](https://backend.commanderspellbook.com/schema/redoc/) and
[Swagger](https://backend.commanderspellbook.com/schema/swagger/) pages describe every endpoint, parameter and field,
and the [API guide](https://spacecowmedia.github.io/commander-spellbook-backend/api) explains how to use them.

## Examples

### Search combos

`q` takes the same search syntax as the [search bar of the site](https://commanderspellbook.com/syntax-guide/),
and `ordering` any sortable field, prefixed by `-` to sort descending:

```ts
const page = await variants.variantsList({
    q: 'ci:temur result:"infinite mana" legal:commander',
    ordering: '-popularity',
    limit: 20,
});
```

`ExplainQueryApi` turns a query into plain English, or tells why it is invalid:

```ts
import { ExplainQueryApi } from '@space-cow-media/spellbook-client';

const explanation = await new ExplainQueryApi(configuration).explainQueryRetrieve({ q: 'ci:temur cards=2' });
console.log(explanation.explanation);
```

### Read a combo

```ts
const variant = await variants.variantsRetrieve({ id: '742-1295' });
console.log(variant.description);
```

The ids of the combos are the ones in the address of their page, like
`https://commanderspellbook.com/combo/742-1295/`.

### Find the combos in a deck

```ts
import { FindMyCombosApi } from '@space-cow-media/spellbook-client';

const findMyCombos = new FindMyCombosApi(configuration);
const { results } = await findMyCombos.findMyCombosCreate({
    deckRequest: {
        commanders: [{ card: 'Tymna the Weaver' }, { card: 'Kraum, Ludevic\'s Opus' }],
        main: [
            { card: 'Thassa\'s Oracle' },
            { card: 'Demonic Consultation' },
            { card: 'Island', quantity: 10 },
        ],
    },
});
console.log(results.included.map((variant) => variant.id));
console.log(results.almostIncluded.map((variant) => variant.id));
```

`included` holds the combos the deck has every card of, `almostIncluded` those it misses one card of, and the
other lists the combos it could have by changing its commanders or colors. The same `deckRequest` is what
`EstimateBracketApi.estimateBracketCreate` takes.

### Read a decklist

`CardListFromUrlApi` reads a deck from a Moxfield, Archidekt, Deckstats or TappedOut link, and
`CardListFromTextApi` from a pasted list:

```ts
import { CardListFromTextApi, CardListFromUrlApi } from '@space-cow-media/spellbook-client';

const fromUrl = await new CardListFromUrlApi(configuration).cardListFromUrlRetrieve({
    url: 'https://www.moxfield.com/decks/...',
});
const fromText = await new CardListFromTextApi(configuration).cardListFromTextCreate({
    body: '1 Sol Ring\n1 Thassa\'s Oracle',
});
```

Both resolve to a `Deck` of `main` and `commanders` cards, ready to send to `findMyCombosCreate`.

### Pages

The lists are paginated by `limit` and `offset`. A page carries `results`, `next` and `previous`, and `count` too
when the request sets `count: true`:

```ts
const firstPage = await variants.variantsList({ q: 'cards=2', limit: 100, count: true });
const secondPage = await variants.variantsList({ q: 'cards=2', limit: 100, offset: 100 });
```

## Configuration

`Configuration` also takes:

- `headers`: headers added to every request. Name your service in `User-Agent` when you call the API from a
  server; browsers send their own.
- `fetchApi`: the `fetch` implementation to use, to add a proxy or retries.
- `middleware`: hooks with `pre`, `post` and `onError` functions that see and can change every request and response.
- `accessToken`: the JWT the endpoints of logged-in users require, obtained from `TokenApi`.

## Errors

A response with an error status rejects with a `ResponseError`, whose `response` is the `fetch` response, while
a network failure rejects with a `FetchError`:

```ts
import { ResponseError } from '@space-cow-media/spellbook-client';

try {
    await variants.variantsRetrieve({ id: 'unknown' });
} catch (error) {
    if (error instanceof ResponseError && error.response.status === 404) {
        console.log('No such combo');
    } else {
        throw error;
    }
}
```

Every method has a `…Raw` twin, such as `variantsListRaw`, resolving to an `ApiResponse` that holds the `raw`
response, headers included, and a `value()` method that reads the model.

## Fair use

- Call the API sparingly, with a few requests per user interaction with your tool. You may be rate limited:
  80 requests per minute should be safe. Handle `429 Too Many Requests` by waiting and retrying.
- Do not page through the API to download every combo: the whole dataset is published as a
  [single JSON file](https://json.commanderspellbook.com/variants.json.gz), refreshed periodically, whose items have
  the same shape as the `/variants/` results. Read it with `VariantFromJSON`.
- You may use the [combo data](https://commanderspellbook.com/terms/#combo-data) and the
  [results of the tools](https://commanderspellbook.com/terms/#tool-results), `FindMyCombosApi` and
  `EstimateBracketApi`, in free and paid products alike. Each has its own conditions in the
  [Terms of Use](https://commanderspellbook.com/terms/), and both require crediting Commander Spellbook.

## Versions

The client ignores the fields it does not know about, so an older version keeps working when the backend adds
new ones. Fields can still be removed or changed between versions: update the client when the backend changes.

## Contributing

The client is generated, so a change belongs in the backend's schema or in the generation script. Report issues
and suggest improvements on the [backend repository](https://github.com/SpaceCowMedia/commander-spellbook-backend/issues).

## License

The client is licensed under [MIT](https://github.com/SpaceCowMedia/commander-spellbook-backend/blob/master/LICENSE).
The data it reads is not: see [Fair use](#fair-use).
