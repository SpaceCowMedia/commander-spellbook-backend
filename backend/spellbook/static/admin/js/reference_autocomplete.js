'use strict';
(() => {
    const source = document.getElementById('reference-syntax');
    if (!source) {
        return;
    }
    // the syntax of references.py, which the page writes for this script instead of it repeating it
    const {
        brackets: [OPEN, CLOSE], aliasPrefix, linePrefix, faceMarker, selectorMarker, keyMarker, aliasMarker,
        featureNameReserved, attributeNameReserved, builtInKeys, neededFeatures: neededFeaturesPrefix, attributeSource,
    } = JSON.parse(source.textContent);
    const PAGE = 8;
    const DEBOUNCE = 150;
    const CARET_KEYS = ['ArrowLeft', 'ArrowRight', 'Home', 'End'];
    const MIRRORED = ['fontFamily', 'fontSize', 'fontStyle', 'fontVariant', 'fontWeight', 'fontStretch', 'lineHeight', 'letterSpacing', 'wordSpacing', 'textTransform', 'textIndent', 'tabSize', 'wordBreak', 'overflowWrap', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth', 'borderStyle'];

    const isFeatureCharacter = character => character !== '\n' && !featureNameReserved.includes(character);
    const isAttributeCharacter = character => character !== '\n' && !attributeNameReserved.includes(character);
    const isDigit = character => character >= '0' && character <= '9';
    const numbers = count => Array.from({ length: count }, (_, index) => index + 1);
    const suggestion = (value, detail = '') => ({ value: String(value), detail });

    function element(tag, { attributes = {}, ...properties } = {}, children = []) {
        const node = Object.assign(document.createElement(tag), properties);
        for (const [name, value] of Object.entries(attributes)) {
            node.setAttribute(name, value);
        }
        node.append(...children);
        return node;
    }

    const list = element('ul', { id: 'reference-autocomplete', className: 'reference-autocomplete', hidden: true, attributes: { role: 'listbox' } });
    // the highlighted entry whole, when the list cuts it
    const flyout = element('div', { className: 'reference-autocomplete-flyout', hidden: true, attributes: { 'aria-hidden': 'true' } });
    // a copy of a field, measuring where a character of the field is drawn
    const mirror = element('div', { attributes: { 'aria-hidden': 'true' } });
    Object.assign(mirror.style, { position: 'absolute', visibility: 'hidden', top: '0', left: '-9999px', overflow: 'hidden', boxSizing: 'border-box' });

    // the list as shown: the field, the name it completes, its entries and the highlighted one
    let state = null;
    // the name the list was closed on, by escape or by picking it, which only a new name opens the list on again
    let dismissed = null;
    // the attribute names listed for the key or the selector the caret is in, every one and the ones
    // matching what is written of it, kept only while the caret stays there, so that each lists them anew
    let attributes = null;
    let debounce = 0;
    let frame = 0;

    function isReferenceField(target) {
        return target instanceof HTMLElement && target.matches('[data-references]') && !target.readOnly && !target.disabled;
    }

    function runOf(text, from, accepts) {
        let index = from;
        while (index < text.length && accepts(text[index])) {
            index++;
        }
        return index;
    }

    // the part of a reference its text so far ends in: the kind of name, where it starts, which characters
    // it holds, and the feature whose copies a selector picks among
    function partOf(text) {
        const whole = (kind, from, accepts, feature) => runOf(text, from, accepts) === text.length ? { kind, from, accepts, feature } : null;
        if (text.startsWith(aliasPrefix)) {
            const end = runOf(text, aliasPrefix.length, isFeatureCharacter);
            return text[end] === keyMarker ? whole('key', end + 1, isAttributeCharacter) : whole('alias', aliasPrefix.length, isFeatureCharacter);
        }
        if (text.startsWith(linePrefix)) {
            return /^[+-]?\d*$/.test(text.slice(linePrefix.length)) ? { kind: 'line', from: linePrefix.length, accepts: isDigit } : null;
        }
        let end = runOf(text, 0, isFeatureCharacter);
        const feature = text.slice(0, end);
        if (end === text.length) {
            return { kind: 'feature', from: 0, accepts: isFeatureCharacter };
        }
        if (text[end] === faceMarker) {
            end = runOf(text, end + 1, isDigit);
        }
        if (text[end] === selectorMarker) {
            const selector = whole('selector', end + 1, isAttributeCharacter, feature);
            if (selector) {
                return selector;
            }
            end = runOf(text, end + 1, isAttributeCharacter);
        }
        return text[end] === keyMarker ? whole('key', end + 1, isAttributeCharacter, feature) : null;
    }

    // the name under the caret, when it is a part of a reference. A selection inside it, as an undo leaves
    // the name it brings back, stands for the caret at its end
    function contextOf(field) {
        const { value, selectionStart, selectionEnd: caret } = field;
        const opening = value.lastIndexOf(OPEN, caret - OPEN.length);
        const inside = opening + OPEN.length;
        // a longer run of the same brackets is plain text
        if (opening < 0 || value.slice(opening, caret).includes('\n') || value.slice(inside, caret).includes(CLOSE) || value[opening - 1] === OPEN[0] || value[inside] === OPEN[0]) {
            return null;
        }
        const part = partOf(value.slice(inside, caret));
        const start = part && inside + part.from;
        if (!part || selectionStart < start) {
            return null;
        }
        // the name goes on past the caret only in a reference closed on its line, as what follows one
        // still being written is plain text, however much of it could be a name
        const rest = value.slice(caret).split('\n', 1)[0];
        const closing = rest.indexOf(CLOSE);
        const end = closing >= 0 && !rest.slice(0, closing).includes(OPEN) ? runOf(value, caret, part.accepts) : caret;
        return { kind: part.kind, feature: part.feature, start, end, token: value.slice(start, caret), key: `${part.kind}:${start}` };
    }

    // the features the rows of the combo need, with the copies they need of each, read from the selects
    // themselves, which hold the picked features whatever select2 cached
    function neededFeatures() {
        const copies = new Map();
        for (const select of document.querySelectorAll(`select[name^="${neededFeaturesPrefix}-"][name$="-feature"]`)) {
            const row = select.name.slice(0, -'feature'.length);
            const control = name => document.getElementsByName(row + name)[0];
            const option = select.selectedOptions[0];
            if (!row.includes('__prefix__') && option?.value && !control('DELETE')?.checked) {
                const name = option.textContent.trim();
                copies.set(name, (copies.get(name) ?? 0) + (parseInt(control('quantity')?.value, 10) || 1));
            }
        }
        return copies;
    }

    // the aliases a text defines, each with the reference it stands for
    function aliasesOf(text) {
        const aliases = new Map();
        for (let opening = text.indexOf(OPEN); opening >= 0;) {
            const closing = text.indexOf(CLOSE, opening + OPEN.length);
            if (closing < 0) {
                break;
            }
            const content = text.slice(opening + OPEN.length, closing);
            const marker = content.lastIndexOf(aliasMarker);
            if (marker > 0 && !content.includes('\n') && !content.startsWith(aliasPrefix) && !aliases.has(content.slice(marker + 1))) {
                aliases.set(content.slice(marker + 1), OPEN + content.slice(0, marker) + CLOSE);
            }
            opening = text.indexOf(OPEN, closing + CLOSE.length);
        }
        return aliases;
    }

    function preview(line) {
        const text = line.trim().replace(/\s+/g, ' ');
        return text.length > 60 ? `${text.slice(0, 59)}…` : text || '(empty line)';
    }

    // the lines a line reference can point at: by number, or below or above its own after a sign
    function lineSuggestions(field, context) {
        const lines = field.value.split('\n');
        const current = field.value.slice(0, context.start).split('\n').length;
        const sign = ['+', '-'].includes(context.token[0]) ? context.token[0] : '';
        const [count, lineOf] = {
            '+': [lines.length - current, offset => current + offset],
            '-': [current - 1, offset => current - offset],
            '': [lines.length, number => number],
        }[sign];
        return numbers(count).map(number => suggestion(sign + number, preview(lines[lineOf(number) - 1])));
    }

    function suggestionsFor(field, context) {
        switch (context.kind) {
            case 'feature':
                return [...neededFeatures()].map(([name, copies]) => suggestion(name, copies > 1 ? `${copies} copies` : ''));
            case 'alias':
                return [...aliasesOf(field.value)].map(([alias, reference]) => suggestion(alias, reference));
            case 'line':
                return lineSuggestions(field, context);
            case 'selector': {
                const copies = neededFeatures().get(context.feature) ?? 0;
                return [...numbers(copies).map(number => suggestion(number, `copy ${number} of ${copies}`)), ...attributeSuggestions(context.token)];
            }
            default:
                return [...builtInKeys.map(key => suggestion(key, 'built-in')), ...attributeSuggestions(context.token)];
        }
    }

    function pagesOf(term) {
        return { term, names: [], page: 0, more: true, loading: false };
    }

    // starts listing the attribute names anew whenever the caret moves to another key or selector
    function trackAttributes(field, context) {
        const key = ['key', 'selector'].includes(context?.kind) ? context.key : null;
        if (attributes?.field === field && attributes.key === key) {
            return;
        }
        clearTimeout(debounce);
        attributes = key === null ? null : { field, key, all: pagesOf(''), term: null };
        if (attributes) {
            load(attributes.all);
        }
    }

    // every attribute name listed so far, and, while there could be more, the ones the admin lists for what
    // is written, asked for once the writing pauses
    function attributeSuggestions(term) {
        const { all } = attributes;
        if (attributes.term?.term !== term) {
            clearTimeout(debounce);
            const pages = attributes.term = term && all.more ? pagesOf(term) : null;
            if (pages) {
                debounce = setTimeout(() => {
                    if (attributes?.term === pages && all.more) {
                        load(pages);
                    }
                }, DEBOUNCE);
            }
        }
        return [...new Set([...all.names, ...attributes.term?.names ?? []])].map(name => suggestion(name, 'attribute'));
    }

    // the attribute pages still to come to the list: every attribute while nothing is written, else the ones
    // matching what is, as the other pages would barely add to a filtered list
    function pagesToCome() {
        const pages = state?.context.token ? attributes?.term : attributes?.all;
        return pages?.more && attributes.field === state.field && attributes.all.more ? pages : null;
    }

    // the next page, once the end of the list comes into view, but never the first page of a term before
    // the writing pauses
    function loadMore() {
        const pages = pagesToCome();
        if (pages?.page) {
            load(pages);
        }
    }

    function load(pages) {
        if (pages.loading || !pages.more) {
            return;
        }
        pages.loading = true;
        const current = attributes;
        const { url, ...parameters } = attributeSource;
        fetch(`${url}?${new URLSearchParams({ ...parameters, term: pages.term, page: pages.page + 1 })}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
            .then(response => response.ok ? response.json() : Promise.reject(response))
            .then(({ results, pagination }) => {
                pages.names.push(...results.map(result => result.text));
                pages.page++;
                pages.more = Boolean(pagination?.more);
            })
            .catch(() => { pages.more = false; })
            .finally(() => {
                pages.loading = false;
                // what arrives refreshes the list, or opens it where nothing matched until then
                if (attributes === current) {
                    update(current.field, true);
                }
            });
    }

    // exact matches first, then prefixes, then the starts of words, then anywhere
    function matchOf(value, query) {
        const text = value.toLowerCase();
        const match = (score, index) => ({ score, index, length: query.length });
        if (text.startsWith(query)) {
            return match(text === query ? 0 : 1, 0);
        }
        let first = -1;
        for (let index = text.indexOf(query); index >= 0; index = text.indexOf(query, index + 1)) {
            if (!/[\p{L}\p{N}]/u.test(text[index - 1])) {
                return match(2, index);
            }
            first = first < 0 ? index : first;
        }
        return first < 0 ? null : match(3, first);
    }

    // the suggestions matching what is written, best first, ties keeping their order
    function ranked(suggestions, token) {
        const query = token.toLowerCase();
        return suggestions
            .map((item, order) => ({ ...item, order, match: matchOf(item.value, query) }))
            .filter(item => item.match)
            .sort((a, b) => a.match.score - b.match.score || a.order - b.order);
    }

    function isDismissed(field, context) {
        return dismissed?.field === field && dismissed.key === context.key && [null, context.token].includes(dismissed.token);
    }

    // shows what completes the name under the caret, opening the list only when asked to, and keeping
    // the highlighted entry while the name stays the same
    function update(field, opening) {
        const context = contextOf(field);
        trackAttributes(field, context);
        if (!context && dismissed?.field === field) {
            dismissed = null;
        }
        const showing = context && !isDismissed(field, context) && (opening || state?.field === field);
        const items = showing ? ranked(suggestionsFor(field, context), context.token) : [];
        if (!items.length || (items.length === 1 && items[0].value === context.token)) {
            hide();
            return;
        }
        const same = state?.field === field && state.context.key === context.key && state.context.token === context.token;
        const active = same ? Math.max(0, items.findIndex(item => item.value === state.items[state.active].value)) : 0;
        state = { field, context, items, active };
        render(same);
    }

    function optionOf({ value, detail, match }, index) {
        const end = match.index + match.length;
        return element('li', { id: `reference-autocomplete-${index}`, attributes: { role: 'option', 'aria-selected': 'false' } }, [
            element('span', { className: 'reference-autocomplete-value' }, [value.slice(0, match.index), element('strong', { textContent: value.slice(match.index, end) }), value.slice(end)]),
            element('span', { className: 'reference-autocomplete-detail', textContent: detail }),
        ]);
    }

    // the list drawn anew, staying where it was scrolled to when only more of the same came, as a page
    function render(same) {
        const { field, items, active } = state;
        const scrolled = list.scrollTop;
        // a modal dialog covers whatever is not inside it
        const host = field.closest('dialog') ?? document.body;
        if (list.parentElement !== host) {
            host.append(list, flyout);
        }
        list.replaceChildren(...items.map(optionOf));
        list.hidden = false;
        field.setAttribute('aria-autocomplete', 'list');
        field.setAttribute('aria-controls', list.id);
        field.setAttribute('aria-expanded', 'true');
        place();
        list.scrollTop = same ? scrolled : 0;
        highlight(active, !same);
        if (list.scrollHeight <= list.clientHeight) {
            loadMore();
        }
    }

    function highlight(index, reveal = true) {
        const option = list.children[index];
        list.children[state.active]?.setAttribute('aria-selected', 'false');
        option.setAttribute('aria-selected', 'true');
        state.active = index;
        state.field.setAttribute('aria-activedescendant', option.id);
        if (reveal) {
            list.scrollTop = Math.min(Math.max(list.scrollTop, option.offsetTop + option.offsetHeight - list.clientHeight), option.offsetTop);
        }
        if (index === state.items.length - 1) {
            loadMore();
        }
        spill();
    }

    // the highlighted entry whole, drawn over its row and past the edge of the list, when the list cuts it
    function spill() {
        const option = state && list.children[state.active];
        const row = option?.getBoundingClientRect();
        const bounds = list.getBoundingClientRect();
        flyout.hidden = !option || ![...option.children].some(span => span.scrollWidth > span.clientWidth) || row.top < bounds.top || row.bottom > bounds.bottom;
        if (!flyout.hidden) {
            flyout.replaceChildren(...[...option.children].map(child => child.cloneNode(true)));
            Object.assign(flyout.style, { top: `${row.top}px`, left: `${row.left}px`, minWidth: `${row.width}px`, maxWidth: `${window.innerWidth - row.left - 4}px` });
        }
    }

    function hide() {
        if (state) {
            state.field.setAttribute('aria-expanded', 'false');
            state.field.removeAttribute('aria-activedescendant');
            state = null;
        }
        list.hidden = true;
        flyout.hidden = true;
        list.replaceChildren();
    }

    // where a character of the field is drawn, measured on the mirror holding the text before it
    function caretRect(field, index) {
        if (!mirror.isConnected) {
            document.body.append(mirror);
        }
        const style = getComputedStyle(field);
        for (const property of MIRRORED) {
            mirror.style[property] = style[property];
        }
        mirror.style.width = `${field.clientWidth + parseFloat(style.borderLeftWidth) + parseFloat(style.borderRightWidth)}px`;
        mirror.style.whiteSpace = field.tagName === 'TEXTAREA' ? 'pre-wrap' : 'pre';
        const marker = element('span', { textContent: field.value.slice(index) || '.' });
        mirror.replaceChildren(field.value.slice(0, index), marker);
        const bounds = field.getBoundingClientRect();
        const line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.25;
        const top = Math.min(Math.max(bounds.top + parseFloat(style.borderTopWidth) + marker.offsetTop - field.scrollTop, bounds.top), bounds.bottom - line);
        const left = Math.min(bounds.left + parseFloat(style.borderLeftWidth) + marker.offsetLeft - field.scrollLeft, bounds.right);
        return { top, left, bottom: top + line };
    }

    // under the name, or above it when the window has no room below
    function place() {
        const caret = caretRect(state.field, state.context.start);
        const below = caret.bottom + 2;
        const above = caret.top - list.offsetHeight - 2;
        list.style.left = `${Math.max(0, Math.min(caret.left, window.innerWidth - list.offsetWidth - 4))}px`;
        list.style.top = `${below + list.offsetHeight > window.innerHeight && above > 0 ? above : below}px`;
    }

    function accept(index) {
        const { field, items } = state;
        const { value } = items[index];
        const context = contextOf(field);
        hide();
        if (!context) {
            return;
        }
        dismissed = { field, key: context.key, token: value };
        if (field.value.slice(context.start, context.end) === value) {
            field.setSelectionRange(context.end, context.end);
            return;
        }
        field.focus();
        field.setSelectionRange(context.start, context.end);
        // typing it keeps the change undoable, where the browser still can
        if (typeof document.execCommand !== 'function' || !document.execCommand('insertText', false, value)) {
            field.setRangeText(value, context.start, context.end, 'end');
            field.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }

    function reposition() {
        if (state && !frame) {
            frame = requestAnimationFrame(() => {
                frame = 0;
                if (state) {
                    place();
                    spill();
                }
            });
        }
    }

    for (const target of [list, flyout]) {
        // the field keeps the focus
        target.addEventListener('mousedown', event => event.preventDefault());
    }
    list.addEventListener('click', event => {
        const option = event.target.closest('[role="option"]');
        if (option && state) {
            accept([...list.children].indexOf(option));
        }
    });
    flyout.addEventListener('click', () => {
        if (state) {
            accept(state.active);
        }
    });
    list.addEventListener('scroll', () => {
        if (state && list.scrollTop + list.clientHeight >= list.scrollHeight - list.lastElementChild.offsetHeight) {
            loadMore();
        }
        spill();
    });

    // undoing brings back what was typed without asking for it again
    document.addEventListener('input', event => {
        if (isReferenceField(event.target) && event.target === document.activeElement && !event.isComposing) {
            update(event.target, !event.inputType?.startsWith('history'));
        }
    });

    document.addEventListener('compositionend', event => {
        if (isReferenceField(event.target)) {
            update(event.target, true);
        }
    });

    // the list follows the caret, and only typing opens it
    for (const type of ['keyup', 'mouseup']) {
        document.addEventListener(type, event => {
            if (state && event.target === state.field && (type === 'mouseup' || CARET_KEYS.includes(event.key))) {
                update(state.field, false);
            }
        });
    }

    // capturing, to come before whatever else the keys do, as the escape a dialog closes with
    document.addEventListener('keydown', event => {
        const field = event.target;
        const modified = event.ctrlKey || event.altKey || event.metaKey;
        if (event.isComposing || !isReferenceField(field)) {
            return;
        }
        if (event.code === 'Space' && event.ctrlKey && !event.altKey && !event.metaKey && !event.shiftKey) {
            event.preventDefault();
            dismissed = null;
            update(field, true);
            return;
        }
        if (state?.field !== field || modified) {
            return;
        }
        const { active, items: { length } } = state;
        const moves = {
            ArrowDown: active + 1 < length ? active + 1 : pagesToCome() ? active : 0,
            ArrowUp: (active - 1 + length) % length,
            PageDown: Math.min(active + PAGE, length - 1),
            PageUp: Math.max(active - PAGE, 0),
        };
        if (event.key in moves) {
            highlight(moves[event.key]);
        } else if ((event.key === 'Enter' || event.key === 'Tab') && !event.shiftKey) {
            accept(active);
        } else if (event.key === 'Escape') {
            dismissed = { field, key: state.context.key, token: null };
            hide();
        } else {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
    }, true);

    document.addEventListener('focusout', event => {
        if (attributes?.field === event.target) {
            trackAttributes(null, null);
        }
        if (state?.field === event.target) {
            hide();
        }
    });

    document.addEventListener('scroll', reposition, true);
    window.addEventListener('resize', reposition);
})();
