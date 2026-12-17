django.jQuery.fn.select2Preview = function(model_name = 'card') {
    return this.select2AdminAutocomplete({
        templateResult: (data) => {
            const elem = django.jQuery(document.createElement('span'));
            elem.addClass('tooltip-in-dropdown');
            elem.text(data.text);
            if (data.id) {
                card_info.remember_preview(data, model_name);
                card_info.setup_preview_tooltip(card_info.preview_key(data, model_name), elem, model_name);
            }
            return elem;
        },
        templateSelection: (data) => {
            const elem = django.jQuery(document.createElement('span'));
            elem.text(data.text);
            if (data.id) {
                card_info.setup_preview_tooltip(card_info.preview_key(data, model_name), elem, model_name);
            }
            return elem;
        },
    }).on('select2:closing', function() {
        django.jQuery('.tooltip-in-dropdown').tooltip('close');
    });
};

django.jQuery.fn.autocompletePreview = function(model_name = 'card') {
    this.textAdminAutocomplete({
        renderItem: (ul, item) => {
            card_info.remember_preview(item.result, model_name);
            const newItem = django.jQuery('<li>')
                .attr('data-value', item.value)
                .text(item.label)
                .appendTo(ul);
            card_info.setup_preview_tooltip(item.value, newItem, model_name);
            return newItem;
        },
    });
    this.not('[id*=__prefix__]').each((i, element) => card_info.setup_input_tooltip(element, model_name));
    return this;
};
