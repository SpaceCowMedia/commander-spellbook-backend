# cython: language_level=3
# cython: boundscheck=False
# cython: wraparound=False
# cython: cdivision=True
# cython: initializedcheck=False
# cython: embedsignature=True
# cython: optimize.use_switch=True
# cython: optimize.unpack_method_calls=True
# cython: infer_types=True
# cython: overflowcheck=False
# cython: profile=False
# cython: annotation_typing=True

cimport cython

from spellbook.variants.variant_data cimport Data

# Methods holding a closure or a generator expression, and the module functions, stay plain compiled defs.


cdef class Override:
    cdef readonly Py_ssize_t owner
    cdef readonly object combo_id
    cdef readonly str field
    cdef readonly str text
    cdef readonly bint is_mana_needed_an_accurate_minimum


cdef class VariantSources:
    cdef readonly Data data
    cdef readonly list combos
    cdef readonly frozenset generator_combo_ids
    cdef readonly list sources
    cdef readonly dict overrides
    cdef readonly dict producers

    cpdef list producers_of(self, object row, object among=*)
    cpdef list producing(self, object feature)
    cpdef tuple ingredients_of(self, Py_ssize_t index)
    cpdef tuple compactness(self, Py_ssize_t index)


cdef class Item:
    cdef readonly tuple order
    cdef readonly object source
    cdef readonly str text
    cdef readonly object combo_id
    cdef readonly object card
    cdef readonly object template


cdef class Value:
    cdef readonly tuple items


cdef class Way:
    cdef public object feature
    cdef public tuple cards
    cdef public tuple templates
    cdef public dict dictionary
    cdef public frozenset sources

    cpdef tuple named(self)


cdef class IngredientPositions:
    cdef readonly dict cards
    cdef readonly dict templates

    cpdef Py_ssize_t of_card(self, object card_id)
    cpdef Py_ssize_t of_template(self, object template_id)


cdef class DictionaryBuilder:
    cdef readonly Data data
    cdef readonly VariantSources variant_sources
    cdef readonly list sources
    cdef readonly dict overrides
    cdef readonly IngredientPositions positions

    cpdef dict own(self, Py_ssize_t index)
    cpdef dict card(self, object card)
    cpdef dict template(self, object template)
    cpdef dict feature_of_card(self, Py_ssize_t index)
    cpdef dict combo(self, Py_ssize_t index, object reached)
    cpdef object produced_row(self, Py_ssize_t index, object feature)
    cpdef dict produced(self, Py_ssize_t index, object feature, dict dictionary)
    cpdef bint fits(self, Py_ssize_t index, frozenset cards, frozenset templates)
    cpdef dict as_producer(self, Py_ssize_t index, object feature, dict dictionary)


cdef class Alternative:
    cdef readonly Way way
    cdef readonly frozenset attribute_ids
    cdef readonly tuple attribute_names


cdef class Offer:
    cdef readonly tuple alternatives
    cdef readonly Py_ssize_t dealt


cdef class SourcedState:
    cdef readonly Py_ssize_t source
    cdef readonly object row


cdef class ByIngredient:
    cdef readonly dict cards
    cdef readonly dict templates

    cpdef object of(self, object ingredient, object default)


cdef class InitialStates(ByIngredient):
    pass


cdef class UsedFaces:
    cdef readonly dict of_cards
    cdef readonly dict of_producers

    cpdef object of(self, object card_id, object feature_id)


cdef class NeededFeatureOverride:
    cdef readonly list rows
    cdef readonly dict location_requests

    cpdef add(self, object row)


cdef class NeededFeatureOverrides(ByIngredient):
    pass


cdef class FieldAssembly:
    cdef readonly str key
    cdef readonly dict texts
    cdef readonly object merge
    cdef readonly object named_by
    cdef readonly object known
    cdef readonly object substitute
    cdef readonly frozenset only_when_included
    cdef readonly object line_ids
    cdef readonly bint numbered
    cdef readonly frozenset included_sources
    cdef readonly frozenset written_sources

    cpdef frozenset find_included_sources(self)
    cpdef bint includes(self, object reference)
    cpdef list named(self, Py_ssize_t source, object reference)


cdef class VariantContext:
    cdef readonly Data data
    cdef readonly dict index
    cdef readonly list sources
    cdef readonly dict written_by_default
    cdef readonly UsedFaces used_faces
    cdef readonly InitialStates initial_states
    cdef readonly NeededFeatureOverrides overrides
    cdef readonly list source_combo_ids
    cdef readonly dict source_of_combo

    cpdef bint knows(self, object combo_id, object reference)
    cpdef bint known(self, Py_ssize_t source, object reference)
    cpdef list named_by(self, Py_ssize_t source, object reference)
    cpdef dict texts_by_source(self, object states, str field)
