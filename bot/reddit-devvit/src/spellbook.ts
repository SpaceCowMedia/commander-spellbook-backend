/**
 * Commander Spellbook lookups and the Markdown the bot posts.
 *
 * This is the TypeScript counterpart of `common/bot_utils.py` and of the text building in
 * `bot/reddit/spellbook_reddit.py`: keep the two in sync until the Python bot is retired.
 */
import { Configuration, PropertiesApi, VariantsApi, type Variant } from '@space-cow-media/spellbook-client';

export const API_URL = 'https://backend.commanderspellbook.com';
export const WEBSITE_URL = 'https://commanderspellbook.com';
export const MAX_SEARCH_RESULTS = 2;

const QUERY_REGEX = /\{\{(.*?)\}\}/g;

export type SpellbookOptions = {
    apiUrl?: string;
    websiteUrl?: string;
    fetch?: typeof fetch;
};

export type DailyCombo = {
    url: string;
    spoiler: boolean;
    comment: string;
};

export function parseQueries(text: string): string[] {
    return Array.from(text.matchAll(QUERY_REGEX), match => match[1]!.trim()).filter(query => query);
}

export function patchQuery(query: string): string {
    const lowered = query.toLowerCase();
    if (['legal', 'banned', 'format'].some(key => lowered.includes(`${key}:`))) {
        return query;
    }
    return `${query} format:commander`;
}

/** Same output as Python's `urllib.parse.quote_plus`, which also keeps parentheses out of Markdown links. */
function encodeQuery(query: string): string {
    return encodeURIComponent(query)
        .replace(/[!'()*]/g, character => `%${character.charCodeAt(0).toString(16).toUpperCase()}`)
        .replace(/%20/g, '+');
}

function quantified(quantity: number, name: string): string {
    return quantity > 1 ? `${quantity}x ${name}` : name;
}

export function computeVariantName(variant: Variant, separator = ' + '): string {
    return [
        ...variant.uses.map(use => quantified(use.quantity, use.card.name)),
        ...variant.requires.map(requirement => quantified(requirement.quantity, requirement.template.name)),
    ].join(separator);
}

export function computeVariantRecipe(variant: Variant): string {
    const results = variant.produces.slice(0, 4).map(result => result.feature.name).join(', ');
    return `${computeVariantName(variant)} ➜ ${results}${variant.produces.length > 4 ? '...' : ''}`;
}

export function computeVariantResults(variant: Variant, separator = '\n'): string {
    return variant.produces.map(result => quantified(result.quantity, result.feature.name)).join(separator);
}

export class Spellbook {
    readonly websiteUrl: string;
    private readonly configuration: Configuration;

    constructor(options: SpellbookOptions = {}) {
        this.websiteUrl = options.websiteUrl ?? WEBSITE_URL;
        this.configuration = new Configuration({
            basePath: options.apiUrl ?? API_URL,
            ...(options.fetch && { fetchApi: options.fetch }),
        });
    }

    urlFromQuery(query: string): string {
        return `${this.websiteUrl}/search?q=${encodeQuery(patchQuery(query))}&groupByCombo=false`;
    }

    urlFromVariantId(variantId: string): string {
        return `${this.websiteUrl}/combo/${variantId}`;
    }

    private variantLink(variant: Variant): string {
        return `[${computeVariantRecipe(variant)}](${this.urlFromVariantId(variant.id)})`;
    }

    /** The reply to a text holding `{{query}}` searches, or `undefined` when it holds none. */
    async processInput(text: string): Promise<string | undefined> {
        const queries = parseQueries(text);
        if (queries.length === 0) {
            return undefined;
        }
        const several = queries.length > 1;
        const bullet = several ? '* ' : '';
        const api = new VariantsApi(this.configuration);
        let reply = '';
        for (const query of queries) {
            const summary = `[\`${query}\`](${this.urlFromQuery(query)})`;
            try {
                const result = await api.variantsList({
                    q: patchQuery(query),
                    limit: MAX_SEARCH_RESULTS,
                    ordering: '-popularity',
                    count: true,
                });
                const count = result.count;
                if (count === null || count === undefined) {
                    reply += `Failed to fetch results for ${summary}\n`;
                } else if (count === 0) {
                    reply += `${bullet}No results found for ${summary}\n`;
                } else if (count === 1) {
                    const link = this.variantLink(result.results[0]!);
                    reply += several ? `* Found 1 result for ${summary}: ${link}\n` : `${link}\n`;
                } else {
                    const more = result.results.length < count;
                    reply += `${bullet}Found ${count} results for ${summary}${more ? ', such as' : ''}:\n`;
                    for (const variant of result.results) {
                        reply += `  1. ${this.variantLink(variant)} (found in ${variant.popularity} decks)\n`;
                    }
                    if (more) {
                        reply += `  1. [and more](${this.urlFromQuery(query)})\n`;
                    }
                }
            } catch (error) {
                console.warn(`Failed to fetch results for "${query}"`, error);
                reply += `${bullet}Failed to fetch results for ${summary}\n`;
            }
        }
        const help = `Use {{query}} to search for combos. Commander Spellbook [syntax guide](${this.websiteUrl}).`;
        return `${reply}\n\n___\n${help}`;
    }

    /** Throws when the backend cannot be reached or has no combo of the day. */
    async dailyCombo(): Promise<DailyCombo> {
        const property = await new PropertiesApi(this.configuration).propertiesRetrieve({ key: 'combo_of_the_day' });
        const variant = await new VariantsApi(this.configuration).variantsRetrieve({ id: property.value });
        return {
            url: this.urlFromVariantId(property.value),
            spoiler: variant.spoiler,
            comment: [
                '## Check out today\'s combo of the day',
                '### Cards',
                `* ${computeVariantName(variant, '\n* ')}`,
                '### Results',
                `* ${computeVariantResults(variant, '\n* ')}`,
                `---\nExplore more combos at [Commander Spellbook](${this.websiteUrl})!`,
            ].join('\n\n'),
        };
    }
}
