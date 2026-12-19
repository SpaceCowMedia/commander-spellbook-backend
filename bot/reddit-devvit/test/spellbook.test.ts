import assert from 'node:assert/strict';
import { test } from 'node:test';
import { MAX_SEARCH_RESULTS, parseQueries, patchQuery } from '../src/spellbook.ts';
import { fakeBot, paginatedSample, variantSample, WEBSITE_URL } from './fakes.ts';

test('queries are the non-empty texts between double braces', () => {
    assert.deepEqual(parseQueries('{{ A }} and {{}} and {{B c}}\n{{not\nclosed}}'), ['A', 'B c']);
});

test('queries default to the commander format', () => {
    assert.equal(patchQuery('A'), 'A format:commander');
    assert.equal(patchQuery('A Legal:vintage'), 'A Legal:vintage');
});

test('text without queries gets no reply', async () => {
    const { backend, bot } = fakeBot();
    assert.equal(await bot.spellbook.processInput('Just chatting about combos'), undefined);
    assert.deepEqual(backend.requests, []);
});

test('query with one result', async () => {
    const { backend, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([variantSample({ id: '1-2', cards: ['A', 'B'], results: ['Win'] })]));
    const reply = await bot.spellbook.processInput('Any combo with {{A}}?');
    assert.ok(reply);
    assert.ok(reply.startsWith(`[A + B ➜ Win](${WEBSITE_URL}/combo/1-2)\n`));
    assert.ok(reply.endsWith(`Use {{query}} to search for combos. Commander Spellbook [syntax guide](${WEBSITE_URL}).`));
    const query = backend.requests.at(-1)!.searchParams;
    assert.equal(query.get('q'), 'A format:commander');
    assert.equal(query.get('limit'), String(MAX_SEARCH_RESULTS));
    assert.equal(query.get('ordering'), '-popularity');
});

test('query with more results than shown', async () => {
    const { backend, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([
        variantSample({ id: '1-2', cards: ['A', 'B'], popularity: 30 }),
        variantSample({ id: '1-3', cards: ['A', 'C'], popularity: 20 }),
    ], 5));
    const reply = await bot.spellbook.processInput('{{A}}');
    assert.ok(reply);
    assert.ok(reply.includes('Found 5 results for [`A`]'));
    assert.ok(reply.includes(', such as:\n'));
    assert.ok(reply.includes(`  1. [A + B ➜ Result A](${WEBSITE_URL}/combo/1-2) (found in 30 decks)\n`));
    assert.ok(reply.includes(`  1. [A + C ➜ Result A](${WEBSITE_URL}/combo/1-3) (found in 20 decks)\n`));
    assert.ok(reply.includes('  1. [and more]('));
});

test('several queries', async () => {
    const { backend, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    const reply = await bot.spellbook.processInput('{{A}} or {{B}}');
    assert.ok(reply);
    assert.ok(reply.includes('* No results found for [`A`]'));
    assert.ok(reply.includes('* No results found for [`B`]'));
});

test('search links are encoded like the other bots encode them', async () => {
    const { backend, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    const reply = await bot.spellbook.processInput('{{Thassa\'s Oracle (x) & more}}');
    assert.ok(reply);
    assert.ok(reply.includes(`(${WEBSITE_URL}/search?q=Thassa%27s+Oracle+%28x%29+%26+more+format%3Acommander&groupByCombo=false)`));
});

test('backend failure', async () => {
    const { backend, bot } = fakeBot();
    backend.respond('/variants/', { detail: 'Server error.' }, 500);
    const reply = await bot.spellbook.processInput('{{A}}');
    assert.ok(reply);
    assert.ok(reply.startsWith('Failed to fetch results for [`A`]'));
});

test('daily combo', async () => {
    const { backend, bot } = fakeBot();
    backend.respond('/properties/combo_of_the_day/', { key: 'combo_of_the_day', value: '1-2', unexpectedField: 'unexpected' });
    backend.respond('/variants/1-2/', variantSample({ id: '1-2', cards: ['A', 'B'], results: ['Win'], spoiler: true }));
    const combo = await bot.spellbook.dailyCombo();
    assert.equal(combo.url, `${WEBSITE_URL}/combo/1-2`);
    assert.equal(combo.spoiler, true);
    assert.equal(combo.comment, [
        '## Check out today\'s combo of the day',
        '',
        '### Cards',
        '',
        '* A',
        '* B',
        '',
        '### Results',
        '',
        '* Win',
        '',
        '---',
        `Explore more combos at [Commander Spellbook](${WEBSITE_URL})!`,
    ].join('\n'));
});
