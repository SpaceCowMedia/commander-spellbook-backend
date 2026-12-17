'use strict';
{
    const sourceOf = element => ({
        app_label: element.dataset.appLabel,
        model_name: element.dataset.modelName,
        ...(element.dataset.fieldName && { field_name: element.dataset.fieldName }),
    });

    // Restarts the select2 of Django's autocomplete widgets with options of their own;
    // extraData(element) adds parameters to each request, and every result carries the keys its model admin adds.
    django.jQuery.fn.select2AdminAutocomplete = function({ extraData = () => ({}), ...options } = {}) {
        return this.each(function() {
            const element = this;
            if (element.id.includes('__prefix__')) {
                return;
            }
            django.jQuery(element).select2(django.jQuery.extend(true, {
                ajax: {
                    data: params => ({
                        term: params.term,
                        page: params.page,
                        ...sourceOf(element),
                        ...extraData(element),
                    }),
                },
            }, options));
        });
    };

    // Completes the text inputs rendered by AutocompleteTextInput with the text of the results of the admin autocomplete;
    // renderItem(ul, item) draws an item, whose result is the whole result of the admin autocomplete.
    django.jQuery.fn.textAdminAutocomplete = function({ extraData = () => ({}), renderItem = null, ...options } = {}) {
        return this.each(function() {
            const element = this;
            if (element.id.includes('__prefix__')) {
                return;
            }
            const autocomplete = django.jQuery(element).autocomplete({
                source: (request, response) => {
                    django.jQuery.ajax({
                        url: element.getAttribute('data-ajax--url'),
                        dataType: 'json',
                        data: { term: request.term, ...sourceOf(element), ...extraData(element) },
                    }).then(
                        data => response(data.results.map(result => ({ label: result.text, value: result.text, result: result }))),
                        () => response([]),
                    );
                },
                minLength: 3,
                ...options,
            }).autocomplete('instance');
            if (renderItem) {
                autocomplete._renderItem = renderItem;
            }
        });
    };

    django.jQuery(function() {
        django.jQuery('.admin-text-autocomplete').textAdminAutocomplete();
    });

    document.addEventListener('formset:added', (event) => {
        django.jQuery(event.target).find('.admin-text-autocomplete').textAdminAutocomplete();
    });
}
