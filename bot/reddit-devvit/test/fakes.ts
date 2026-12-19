import type { OnCommentCreateRequest, OnMentionInCommentCreateRequest, OnPostCreateRequest } from '@devvit/web/shared';
import type { BotDependencies, Reddit } from '../src/bot.ts';
import { Spellbook } from '../src/spellbook.ts';

export const BOT_USERNAME = 'spellbookbot';
export const API_URL = 'https://backend.test';
export const WEBSITE_URL = 'https://website.test';

type VariantSample = {
    id?: string;
    cards?: string[];
    results?: string[];
    popularity?: number;
    spoiler?: boolean;
};

/** A variant as the backend serializes it, with a field the client does not know about. */
export function variantSample({ id = '1-2', cards = ['A', 'B'], results = ['Result A'], popularity = 1, spoiler = false }: VariantSample = {}) {
    return {
        id,
        uses: cards.map(name => ({ card: { name }, quantity: 1 })),
        requires: [],
        produces: results.map(name => ({ feature: { name }, quantity: 1 })),
        of: [],
        includes: [],
        popularity,
        spoiler,
        unexpectedField: 'unexpected',
    };
}

export function paginatedSample(results: object[], count: number | null = results.length) {
    return { count, next: null, previous: null, results };
}

/** Stands in for the backend: answers each path with the response registered for it. */
export class FakeBackend {
    readonly requests: URL[] = [];
    private readonly responses = new Map<string, { status: number; body: unknown }>();

    respond(path: string, body: unknown, status = 200): void {
        this.responses.set(path, { status, body });
    }

    readonly fetch: typeof fetch = async input => {
        const url = new URL(input instanceof Request ? input.url : input);
        this.requests.push(url);
        const response = this.responses.get(url.pathname) ?? { status: 404, body: { detail: 'Not found.' } };
        return Response.json(response.body, { status: response.status });
    };
}

/** Stands in for Devvit's Reddit client, recording what the bot posts. */
export class FakeReddit implements Reddit {
    readonly comments: { id: string; text: string }[] = [];
    readonly posts: Parameters<Reddit['submitPost']>[0][] = [];
    readonly existing = new Map<string, { authorName: string; body?: string }>();
    failing = false;

    async submitComment(options: { id: `t1_${string}` | `t3_${string}`; text: string }) {
        if (this.failing) {
            throw new Error('Forbidden');
        }
        this.comments.push(options);
    }

    async submitPost(options: Parameters<Reddit['submitPost']>[0]) {
        this.posts.push(options);
        return { id: 't3_daily' as const };
    }

    async getCommentById(id: string) {
        const comment = this.existing.get(id);
        if (!comment) {
            throw new Error(`No comment ${id}`);
        }
        return { authorName: comment.authorName, body: comment.body ?? '' };
    }

    async getPostById(id: string) {
        const post = this.existing.get(id);
        if (!post) {
            throw new Error(`No post ${id}`);
        }
        return { authorName: post.authorName };
    }
}

export function fakeBot() {
    const backend = new FakeBackend();
    const reddit = new FakeReddit();
    const claimed = new Set<string>();
    const bot: BotDependencies = {
        spellbook: new Spellbook({ apiUrl: API_URL, websiteUrl: WEBSITE_URL, fetch: backend.fetch }),
        reddit,
        botUsername: async () => BOT_USERNAME,
        claim: async key => !claimed.has(key) && Boolean(claimed.add(key)),
    };
    return { backend, reddit, bot };
}

export function commentEvent(body: string, { id = 't1_comment', parentId = 't3_post', author = 'someone' } = {}) {
    return { type: 'CommentCreate', comment: { id, parentId, body }, author: { name: author } } as OnCommentCreateRequest;
}

export function postEvent(title: string, selftext: string, { id = 't3_post', author = 'someone' } = {}) {
    return { type: 'PostCreate', post: { id, title, selftext }, author: { name: author } } as OnPostCreateRequest;
}

export function mentionEvent(body: string, options: Parameters<typeof commentEvent>[1] = {}) {
    return { ...commentEvent(body, options), type: 'MentionInCommentCreate', mentions: {} } as OnMentionInCommentCreateRequest;
}
