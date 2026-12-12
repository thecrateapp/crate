#include "CrateAtomics.h"

#include <stdatomic.h>
#include <stdlib.h>

_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2, "64-bit atomics must be lock-free");

struct CrateAtomicWord {
    _Atomic(uint64_t) value;
};

CrateAtomicWord *crate_atomic_word_create(uint64_t initial) {
    CrateAtomicWord *word = malloc(sizeof(CrateAtomicWord));
    if (word == NULL) abort();
    atomic_init(&word->value, initial);
    return word;
}

void crate_atomic_word_destroy(CrateAtomicWord *word) {
    free(word);
}

uint64_t crate_atomic_word_load(const CrateAtomicWord *word) {
    return atomic_load_explicit(&((CrateAtomicWord *)word)->value, memory_order_acquire);
}

void crate_atomic_word_store(CrateAtomicWord *word, uint64_t value) {
    atomic_store_explicit(&word->value, value, memory_order_release);
}

uint64_t crate_atomic_word_increment(CrateAtomicWord *word) {
    return atomic_fetch_add_explicit(&word->value, 1, memory_order_acq_rel) + 1;
}

int crate_atomic_word_is_lock_free(const CrateAtomicWord *word) {
    return atomic_is_lock_free(&word->value);
}
