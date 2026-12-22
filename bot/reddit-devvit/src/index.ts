/**
 * Devvit entry point: Reddit POSTs every trigger and scheduled task declared in `devvit.json`
 * to this server, one event per request.
 */
import type { IncomingMessage } from 'node:http';
import { context, createServer, getServerPort, reddit, redis, settings } from '@devvit/web/server';
import { type BotDependencies, handleComment, handlePost, postDailyCombo } from './bot.ts';
import { Spellbook } from './spellbook.ts';

/** How long an event is remembered as handled, to drop repeated deliveries. */
const CLAIM_SECONDS = 7 * 24 * 60 * 60;

let botUsername: string | undefined;

const bot: BotDependencies = {
    spellbook: new Spellbook(),
    reddit,
    async botUsername() {
        botUsername ??= (await reddit.getAppUser())?.username ?? context.appSlug;
        return botUsername;
    },
    async claim(key) {
        // A comment that mentions the bot in a community that installed it reaches two
        // installations, which share only the global storage.
        try {
            return await claimIn(redis.global, key);
        } catch (error) {
            console.warn('Global storage is not available, repeated answers are only prevented per community', error);
            return await claimIn(redis, key);
        }
    },
};

async function claimIn(storage: Pick<typeof redis, 'incrBy' | 'expire'>, key: string): Promise<boolean> {
    const claims = await storage.incrBy(`claim:${key}`, 1);
    if (claims > 1) {
        return false;
    }
    await storage.expire(`claim:${key}`, CLAIM_SECONDS);
    return true;
}

const routes: Record<string, (body: any) => Promise<void>> = {
    '/internal/triggers/post-create': event => handlePost(event, bot),
    '/internal/triggers/comment-create': event => handleComment(event, bot),
    '/internal/triggers/mention-in-comment-create': event => handleComment(event, bot),
    '/internal/scheduler/daily-combo': async () => {
        if (await settings.get<boolean>('dailyCombo')) {
            await postDailyCombo(context.subredditName, bot);
        }
    },
};

function readJson(request: IncomingMessage): Promise<unknown> {
    return new Promise((resolve, reject) => {
        const chunks: Buffer[] = [];
        request.on('data', chunk => chunks.push(chunk));
        request.on('error', reject);
        request.on('end', () => {
            try {
                const body = Buffer.concat(chunks).toString('utf8');
                resolve(body ? JSON.parse(body) : {});
            } catch (error) {
                reject(error);
            }
        });
    });
}

const server = createServer(async (request, response) => {
    const route = request.method === 'POST' && request.url ? routes[request.url.split('?')[0]!] : undefined;
    let status = 200;
    if (!route) {
        status = 404;
    } else {
        try {
            await route(await readJson(request));
        } catch (error) {
            console.error(`Failed to handle ${request.url}`, error);
            status = 500;
        }
    }
    response.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(status === 200 ? {} : { status: 'error' }));
});

server.on('error', error => console.error('Server error', error));
server.listen(getServerPort());
