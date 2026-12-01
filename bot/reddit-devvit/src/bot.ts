/**
 * What the bot does on Reddit, written against the few Reddit calls it needs so that it can be
 * tested without the Devvit runtime. Counterpart of `bot/reddit/spellbook_reddit.py`.
 */
import type { OnCommentCreateRequest, OnPostCreateRequest } from '@devvit/web/shared';
import type { Spellbook } from './spellbook.ts';

export const DAILY_COMBO_TITLE = '♾️ New Combo of the Day! ♾️';

export const GOOD_BOT_RESPONSES = [
    'Thank you! I try my best to help.',
    'I appreciate the kind words!',
    'I am here to help!',
    'I am glad you think so!',
    'Thank you for the compliment!',
    '👍',
    '😊',
];

export const THANKS_RESPONSES = [
    'You are welcome!',
    'No problem!',
    'I am happy to help!',
];

const GOOD_BOT_GREETING_PATTERN = /^(?:(?:good|amazing|great) (?:bot|job)|gj)/i;
const THANKS_GREETING_PATTERN = /^(?:thanks|thank you).{0,20}$/i;

type CommentId = `t1_${string}`;
type PostId = `t3_${string}`;

/** The subset of Devvit's `reddit` client the bot uses. */
export type Reddit = {
    submitComment(options: { id: CommentId | PostId; text: string }): Promise<unknown>;
    submitPost(options: {
        subredditName: string;
        title: string;
        url: string;
        sendreplies: boolean;
        spoiler: boolean;
    }): Promise<{ id: PostId }>;
    getCommentById(id: CommentId): Promise<{ authorName: string; body: string }>;
    getPostById(id: PostId): Promise<{ authorName: string }>;
};

export type BotDependencies = {
    spellbook: Spellbook;
    reddit: Reddit;
    /** The username of the account the app posts as. */
    botUsername(): Promise<string>;
    /**
     * Marks a post or comment as being handled, resolving to `false` if it already was: Reddit
     * may deliver the same one more than once, and the bot must not answer twice.
     */
    claim(key: string): Promise<boolean>;
};

function sameUser(a: string, b: string): boolean {
    return a.toLowerCase() === b.toLowerCase();
}

function isId<Prefix extends 't1_' | 't3_'>(id: string, prefix: Prefix): id is `${Prefix}${string}` {
    return id.startsWith(prefix);
}

function randomChoice<T>(items: readonly T[]): T {
    return items[Math.floor(Math.random() * items.length)]!;
}

/** Replies, logging the failure instead of raising it: a reply that cannot be posted must not fail the event. */
async function reply(reddit: Reddit, id: CommentId | PostId, text: string): Promise<void> {
    try {
        await reddit.submitComment({ id, text });
    } catch (error) {
        console.error(`Failed to post reply to ${id}`, error);
    }
}

export async function handlePost(event: OnPostCreateRequest, bot: BotDependencies): Promise<void> {
    const { post, author } = event;
    if (!post || !author || !isId(post.id, 't3_')) {
        return;
    }
    if (sameUser(author.name, await bot.botUsername())) {
        return;
    }
    const answer = await bot.spellbook.processInput(`# ${post.title}\n\n${post.selftext}`);
    if (answer && await bot.claim(`answered:${post.id}`)) {
        await reply(bot.reddit, post.id, answer);
    }
}

/**
 * Answers a comment. Comments reach the bot from the communities that installed it and, when
 * they mention it, from anywhere on Reddit: a comment may come both ways.
 */
export async function handleComment(event: Pick<OnCommentCreateRequest, 'comment' | 'author'>, bot: BotDependencies): Promise<void> {
    const { comment, author } = event;
    if (!comment || !author || !isId(comment.id, 't1_')) {
        return;
    }
    const botUsername = await bot.botUsername();
    if (sameUser(author.name, botUsername)) {
        return;
    }
    const text = comment.body.trim();
    const answer = await bot.spellbook.processInput(text) ?? await greetingAnswer(text, comment.parentId, botUsername, bot.reddit);
    if (answer && await bot.claim(`answered:${comment.id}`)) {
        await reply(bot.reddit, comment.id, answer);
    }
}

/** The answer to a "good bot" or "thanks" said in reply to the bot, if that is what the text is. */
async function greetingAnswer(text: string, parentId: string, botUsername: string, reddit: Reddit): Promise<string | undefined> {
    const responses = GOOD_BOT_GREETING_PATTERN.test(text)
        ? GOOD_BOT_RESPONSES
        : THANKS_GREETING_PATTERN.test(text)
            ? THANKS_RESPONSES
            : undefined;
    if (!responses) {
        return undefined;
    }
    let parent: { authorName: string; body?: string };
    try {
        if (isId(parentId, 't1_')) {
            parent = await reddit.getCommentById(parentId);
        } else if (isId(parentId, 't3_')) {
            parent = await reddit.getPostById(parentId);
        } else {
            return undefined;
        }
    } catch (error) {
        console.error(`Failed to load ${parentId}`, error);
        return undefined;
    }
    if (!sameUser(parent.authorName, botUsername)) {
        return undefined;
    }
    // the parent is itself an answer to a greeting: close the exchange instead of chatting on
    if (parent.body !== undefined && [...GOOD_BOT_RESPONSES, ...THANKS_RESPONSES].includes(parent.body)) {
        return '👍';
    }
    return randomChoice(responses);
}

/** Posts the combo of the day to the given subreddit, at most once per day. */
export async function postDailyCombo(subredditName: string, bot: BotDependencies, now = new Date()): Promise<void> {
    let combo;
    try {
        combo = await bot.spellbook.dailyCombo();
    } catch (error) {
        console.error('Failed to fetch combo of the day', error);
        return;
    }
    if (!await bot.claim(`daily:${subredditName.toLowerCase()}:${now.toISOString().slice(0, 10)}`)) {
        return;
    }
    try {
        const post = await bot.reddit.submitPost({
            subredditName,
            title: DAILY_COMBO_TITLE,
            url: combo.url,
            sendreplies: false,
            spoiler: combo.spoiler,
        });
        console.info(`Posted daily combo: ${post.id}`);
        await bot.reddit.submitComment({ id: post.id, text: combo.comment });
    } catch (error) {
        console.error('Failed to post daily combo', error);
    }
}
