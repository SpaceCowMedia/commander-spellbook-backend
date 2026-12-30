'use strict';
const card_info = {
    cache: {},
    preview_source: document.currentScript,
    preview_image_fields: ['image_uri_front_normal', 'image_uri_back_normal'],
    get_cardface_text: function (card) {
        return `${card.name}  ${card.mana_cost} - ${card.type_line}\n\n${card.oracle_text}`.replace('"', '\'');
    },
    get_card_text: function (card) {
        if (card.card_faces && card.card_faces.length > 0) {
            return card
                .card_faces
                .map(this.get_cardface_text)
                .join('\n🔄\n');
        }
        return this.get_cardface_text(card);
    },
    get_cardface_image_html: function (card) {
        const alt = this.get_cardface_text(card);
        const html = `<img class="card-image" src="${card.image_uris.grid}" alt="${alt}"/>`;
        return html;
    },
    get_card_image_html: function (card) {
        if (card.image_uris) {
            return this.get_cardface_image_html(card);
        }
        if (card.card_faces && card.card_faces.length > 0) {
            return card
                .card_faces
                .filter(face => face.image_uris)
                .map(this.get_cardface_image_html.bind(this))
                .join('');
        }
        return '';
    },
    fetch_card_info: async function (name) {
        return await django.jQuery.ajax({
            url: 'https://api.scryfall.com/cards/named',
            dataType: 'json',
            data: {
                exact: name,
                format: 'json'
            },
        });
    },
    fetch_card_oracle_info: async function (oracle_id) {
        return await django.jQuery.ajax({
            type: 'POST',
            url: 'https://api.scryfall.com/cards/collection',
            dataType: 'json',
            contentType: 'application/json',
            data: JSON.stringify({
                identifiers: [{
                    oracle_id: oracle_id
                }]
            }),
        });
    },
    fetch_card_html: async function (name) {
        const data = await this.fetch_card_info(name);
        return this.get_card_image_html(data);
    },
    fetch_card_oracle_html: async function (oracle_id) {
        const data = await this.fetch_card_oracle_info(oracle_id);
        if (data.data && data.data.length > 0) {
            return this.get_card_image_html(data.data[0]);
        }
        throw new Error('No card found');
    },
    get_preview_html: function (card) {
        return this.preview_image_fields
            .map(field => card[field])
            .filter(src => src)
            .map(src => django.jQuery('<img>', { class: 'card-image', src: src, alt: card.text }).prop('outerHTML'))
            .join('');
    },
    // a box titled like the admin modules, holding a preview
    get_preview_box: function (title, ...children) {
        return django.jQuery('<div>', { class: 'preview-box' }).append(django.jQuery('<div>', { class: 'preview-title', text: title }), ...children);
    },
    // a line of at most `size` cards `height` centimeters tall, as many as the window fits whole,
    // rolling one card at a time through them all when they are more
    get_roll_html: function (cards, size, height) {
        const card_width = height * 96 / 2.54 * 488 / 680 + 6;
        size = Math.max(1, Math.min(size, Math.floor((window.innerWidth - 80) / card_width)));
        const items = cards.map(card => {
            const image = (card.used_face === 2 && card.image_uri_back_normal) || card.image_uri_front_normal;
            return django.jQuery('<span>', { class: 'card-roll-item', title: card.text }).append(
                image
                    ? django.jQuery('<img>', { class: 'card-image', src: image, alt: card.text })
                    : django.jQuery('<span>', { class: 'card-placeholder', text: card.text }),
                card.quantity > 1 ? django.jQuery('<span>', { class: 'card-roll-quantity', text: `${card.quantity}x` }) : null,
            );
        });
        const rolling = cards.length > size;
        // the first cards come again after the last, so that the line can roll on into them before starting over
        const track = django.jQuery('<div>', { class: 'card-roll-track' }).append(items, rolling ? items.slice(0, size).map(item => item.clone()) : []);
        const roll = django.jQuery('<div>', { class: 'card-roll', style: `--card-height: ${height}cm; --roll-size: ${Math.min(size, cards.length)}` })
            .append(django.jQuery('<div>', { class: 'card-roll-viewport' }).append(track));
        if (!rolling) {
            return roll;
        }
        const dots = cards.map((card, i) => django.jQuery('<span>', { class: 'card-roll-dot' }).toggleClass('shown', i === 0));
        const name = size === 1 ? django.jQuery('<span>', { class: 'card-roll-card', text: cards[0].text }) : null;
        roll.append(django.jQuery('<div>', { class: 'card-roll-footer' }).append(name, django.jQuery('<span>', { class: 'card-roll-dots' }).append(dots)));
        const move = position => track.css('transform', `translateX(calc(${-position} * (var(--card-width) + var(--roll-gap))))`);
        let shown = 0;
        const timer = setInterval(() => {
            if (!roll[0].isConnected) {
                clearInterval(timer);
                return;
            }
            dots[shown].removeClass('shown');
            shown += 1;
            move(shown);
            if (shown === cards.length) {
                shown = 0;
                track.one('transitionend', () => {
                    track.addClass('instant');
                    move(0);
                    track[0].getBoundingClientRect();
                    track.removeClass('instant');
                });
            }
            dots[shown].addClass('shown');
            name?.text(cards[shown].text);
        }, 1500);
        return roll;
    },
    get_examples_html: function (template) {
        const examples = template.examples ?? [];
        return examples.length ? this.get_preview_box(template.text, this.get_roll_html(examples, 1, 10)) : '';
    },
    get_recipe_html: function (recipe, label) {
        if (!recipe.id) {
            return '';
        }
        const chips = (items, kind) => items.map(item => django.jQuery('<span>', { class: `recipe-chip recipe-chip-${kind}`, text: (item.quantity > 1 ? `${item.quantity}x ` : '') + item.text }));
        const ingredients = [...chips(recipe.templates, 'template'), ...chips(recipe.needs, 'feature')];
        const results = chips(recipe.produces, 'result');
        return this.get_preview_box(
            `${label} ${recipe.id} · ${recipe.status}`,
            recipe.cards.length ? this.get_roll_html(recipe.cards, 5, 7) : null,
            ingredients.length ? django.jQuery('<div>', { class: 'recipe-chips' }).append(ingredients) : null,
            results.length ? django.jQuery('<div>', { class: 'recipe-results' }).append(
                django.jQuery('<div>', { class: 'recipe-results-label', text: `${results.length} ${results.length === 1 ? 'result' : 'results'}` }),
                django.jQuery('<div>', { class: 'recipe-results-viewport' }).append(django.jQuery('<div>', { class: 'recipe-chips' }).append(results)),
            ) : null,
        );
    },
    // results past the lines their viewport shows scroll into view and back, once the preview is on the page and can be measured
    scroll_overflowing_results: function (root) {
        root.find('.recipe-results-viewport').each((_, viewport) => {
            const overflow = viewport.scrollHeight - viewport.clientHeight;
            if (overflow > 1) {
                viewport.classList.add('overflowing');
                viewport.style.setProperty('--overflow', `${overflow}px`);
                viewport.style.setProperty('--scroll-duration', `${3 + overflow / 12}s`);
            }
        });
    },
    // how each model is previewed, and whether a preview is looked up by name or by primary key
    previews: {
        card: { by: 'name', render: card => card_info.get_preview_html(card) },
        template: { by: 'name', render: template => card_info.get_examples_html(template) },
        combo: { by: 'pk', render: combo => card_info.get_recipe_html(combo, 'Combo') },
        variant: { by: 'pk', render: variant => card_info.get_recipe_html(variant, 'Variant') },
    },
    preview_key: function (result, model_name = 'card') {
        return this.previews[model_name].by === 'pk' ? result.id : result.text;
    },
    fetch_preview: function (key, model_name = 'card') {
        key = String(key).trim();
        const cache = this.cache[model_name] ??= {};
        if (!(key in cache)) {
            cache[key] = key
                ? Promise.resolve(django.jQuery.ajax({
                    url: this.preview_source.getAttribute('data-ajax--url'),
                    dataType: 'json',
                    data: {
                        [this.previews[model_name].by === 'pk' ? 'pk' : 'term']: key,
                        app_label: this.preview_source.dataset.appLabel,
                        model_name: model_name,
                    },
                })).then(data => data.results[0] ?? {}, () => ({}))
                : Promise.resolve({});
        }
        return cache[key];
    },
    fetch_preview_html: function (key, model_name = 'card') {
        return this.fetch_preview(key, model_name).then(this.previews[model_name].render);
    },
    remember_preview: function (result, model_name = 'card') {
        (this.cache[model_name] ??= {})[this.preview_key(result, model_name)] ??= Promise.resolve(result);
    },
    // the primary key of an object from the path of its admin change page, undoing the quoting of the admin
    pk_from_change_path: function (path, url) {
        const [prefix, suffix] = url.split('__pk__');
        if (!path.startsWith(prefix) || !path.endsWith(suffix) || path.length <= prefix.length + suffix.length) {
            return null;
        }
        const quoted = path.slice(prefix.length, path.length - suffix.length);
        return quoted.includes('/') ? null : quoted.replace(/_([0-9A-F]{2})/g, (_, code) => String.fromCharCode(parseInt(code, 16)));
    },
    setup_link_tooltips: function (root = document) {
        const urls = JSON.parse(this.preview_source.dataset.previewLinks ?? '{}');
        django.jQuery(root).find('a[href]').each((_, link) => {
            for (const [model_name, url] of Object.entries(urls)) {
                const pk = this.pk_from_change_path(link.pathname, url);
                if (pk !== null) {
                    this.setup_preview_tooltip(pk, link, model_name);
                    return;
                }
            }
        });
    },
    update_card_image: function (card_name, element) {
        this.fetch_card_html(card_name).then(function (html) {
            element.innerHTML = html;
        });
    },
    update_card_oracle_image: function (oracle_id, element) {
        this.fetch_card_oracle_html(oracle_id).then(function (html) {
            element.innerHTML = html;
        });
    },
    setup_image_tooltip: function (element, fetch_html) {
        const tooltip = django.jQuery(element).tooltip({
            items: element,
            classes: {
                "ui-tooltip": "ui-corner-all ui-widget-shadow card-info-tooltip"
            },
            content: next => {
                fetch_html().then(html => {
                    next(html);
                    if (html instanceof django.jQuery) {
                        // the tooltip puts its content on the page on a timer of its own, which runs before this one
                        setTimeout(() => this.scroll_overflowing_results(html));
                    }
                }, () => next(''));
            },
            show: 200,
            hide: 200,
            position: { my: "left+20 center", at: "right center", collision: "flipfit" },
            track: true,
            create: function(ev, ui) {
                django.jQuery(this).data("ui-tooltip").liveRegion.remove();
            }
        }).dblclick(function() {
            django.jQuery(this).tooltip('close');
        });
        // a preview opened by focus closes only on blur: the focus a page gives back to a link right-clicked before switching tabs left it stuck open
        tooltip.off('focusin' + tooltip.tooltip('instance').eventNamespace);
    },
    setup_input_tooltip: function (element, model_name = 'card') {
        this.setup_image_tooltip(element, () => this.fetch_preview_html(element.value, model_name));
        django.jQuery(element).on('input', function() {
            django.jQuery(this).tooltip('close');
        });
    },
    setup_preview_tooltip: function (name, element, model_name = 'card') {
        this.setup_image_tooltip(element, () => this.fetch_preview_html(name, model_name));
    },
    setup_tooltip: function (card_name, element, image=true) {
        if (image) {
            this.setup_preview_tooltip(card_name, element);
        } else {
            element.title = 'Loading..';
            element.onmouseover = () => {
                if (element.title === 'Loading..') {
                    element.title = 'Loading...';
                    this.fetch_card_info(card_name)
                        .then(this.get_card_text.bind(this))
                        .then(text => {
                            element.title = text;
                        });
                }
            };
        }
    }
};

django.jQuery(() => card_info.setup_link_tooltips());
