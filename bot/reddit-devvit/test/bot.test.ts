import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DAILY_COMBO_TITLE, GOOD_BOT_RESPONSES, handleComment, handlePost, postDailyCombo, THANKS_RESPONSES } from '../src/bot.ts';
import { BOT_USERNAME, commentEvent, fakeBot, mentionEvent, paginatedSample, postEvent, variantSample, WEBSITE_URL } from './fakes.ts';

test('comments are answered, the bot\'s own are not', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    await handleComment(commentEvent('{{A}}', { id: 't1_a' }), bot);
    // the bot's own answers hold "{{query}}", so answering them would never end
    await handleComment(commentEvent('{{B}}', { id: 't1_b', author: 'SpellbookBot' }), bot);
    assert.deepEqual(reddit.comments.map(comment => comment.id), ['t1_a']);
    assert.ok(reddit.comments[0]!.text.includes('No results found for [`A`]'));
    assert.deepEqual(backend.requests.map(request => request.searchParams.get('q')), ['A format:commander']);
});

test('posts are answered from their title and text', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    await handlePost(postEvent('About {{A}}', 'and {{B}}'), bot);
    await handlePost(postEvent('No query here', ''), bot);
    await handlePost(postEvent('{{C}}', '', { author: BOT_USERNAME }), bot);
    assert.deepEqual(reddit.comments.map(comment => comment.id), ['t3_post']);
    assert.deepEqual(backend.requests.map(request => request.searchParams.get('q')), ['A format:commander', 'B format:commander']);
});

test('an event delivered twice is answered once', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    await handleComment(commentEvent('{{A}}'), bot);
    await handleComment(commentEvent('{{A}}'), bot);
    assert.equal(reddit.comments.length, 1);
});

test('mentions are answered like any other comment', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    reddit.existing.set('t1_answer', { authorName: BOT_USERNAME, body: 'Found 2 results' });
    await handleComment(mentionEvent(`u/${BOT_USERNAME} {{A}}`, { id: 't1_a' }), bot);
    await handleComment(mentionEvent(`thanks u/${BOT_USERNAME}`, { id: 't1_b', parentId: 't1_answer' }), bot);
    await handleComment(mentionEvent(`Have you tried u/${BOT_USERNAME}?`, { id: 't1_c' }), bot);
    assert.deepEqual(reddit.comments.map(comment => comment.id), ['t1_a', 't1_b']);
    assert.ok(reddit.comments[0]!.text.includes('No results found for [`A`]'));
    assert.ok(THANKS_RESPONSES.includes(reddit.comments[1]!.text));
});

test('a mention in a community with the app installed is answered once', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    await handleComment(commentEvent(`u/${BOT_USERNAME} {{A}}`), bot);
    await handleComment(mentionEvent(`u/${BOT_USERNAME} {{A}}`), bot);
    assert.equal(reddit.comments.length, 1);
});

test('a reply that cannot be posted does not fail the event', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/variants/', paginatedSample([]));
    reddit.failing = true;
    await handleComment(commentEvent('{{A}}'), bot);
    assert.deepEqual(reddit.comments, []);
});

test('greetings to the bot are answered', async () => {
    for (const [body, responses] of [['Good bot', GOOD_BOT_RESPONSES], ['thank you!', THANKS_RESPONSES]] as const) {
        const { backend, reddit, bot } = fakeBot();
        reddit.existing.set('t1_answer', { authorName: BOT_USERNAME, body: 'Found 2 results' });
        reddit.existing.set('t3_daily', { authorName: BOT_USERNAME });
        await handleComment(commentEvent(body, { id: 't1_a', parentId: 't1_answer' }), bot);
        await handleComment(commentEvent(body, { id: 't1_b', parentId: 't3_daily' }), bot);
        assert.deepEqual(reddit.comments.map(comment => comment.id), ['t1_a', 't1_b']);
        for (const comment of reddit.comments) {
            assert.ok(responses.includes(comment.text));
        }
        assert.deepEqual(backend.requests, []);
    }
});

test('a greeting in reply to a greeting answer closes the exchange', async () => {
    const { reddit, bot } = fakeBot();
    reddit.existing.set('t1_answer', { authorName: BOT_USERNAME, body: THANKS_RESPONSES[0]! });
    await handleComment(commentEvent('good bot', { parentId: 't1_answer' }), bot);
    assert.deepEqual(reddit.comments.map(comment => comment.text), ['👍']);
});

test('greetings to someone else are ignored', async () => {
    const { reddit, bot } = fakeBot();
    reddit.existing.set('t1_other', { authorName: 'someone', body: 'I am not a bot' });
    await handleComment(commentEvent('Good bot', { parentId: 't1_other' }), bot);
    await handleComment(commentEvent('Good bot', { parentId: 't1_missing' }), bot);
    await handleComment(commentEvent('Nice combo, thanks to whoever found it'), bot);
    assert.deepEqual(reddit.comments, []);
});

test('daily combo is posted once a day', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/properties/combo_of_the_day/', { key: 'combo_of_the_day', value: '1-2' });
    backend.respond('/variants/1-2/', variantSample({ id: '1-2', cards: ['A', 'B'], results: ['Win'], spoiler: true }));
    const today = new Date('2026-11-29T16:05:00Z');
    await postDailyCombo('CommanderSpellbook', bot, today);
    await postDailyCombo('CommanderSpellbook', bot, today);
    assert.deepEqual(reddit.posts, [{
        subredditName: 'CommanderSpellbook',
        title: DAILY_COMBO_TITLE,
        url: `${WEBSITE_URL}/combo/1-2`,
        sendreplies: false,
        spoiler: true,
    }]);
    assert.deepEqual(reddit.comments.map(comment => comment.id), ['t3_daily']);
    assert.ok(reddit.comments[0]!.text.includes('### Cards\n\n* A\n* B\n'));
    assert.ok(reddit.comments[0]!.text.includes('### Results\n\n* Win\n'));
    await postDailyCombo('CommanderSpellbook', bot, new Date('2026-11-30T16:05:00Z'));
    assert.equal(reddit.posts.length, 2);
    await postDailyCombo('AnotherCommunity', bot, today);
    assert.equal(reddit.posts.length, 3);
});

test('daily combo is skipped when the backend fails', async () => {
    const { backend, reddit, bot } = fakeBot();
    backend.respond('/properties/combo_of_the_day/', { detail: 'Server error.' }, 500);
    await postDailyCombo('CommanderSpellbook', bot);
    assert.deepEqual(reddit.posts, []);
});
