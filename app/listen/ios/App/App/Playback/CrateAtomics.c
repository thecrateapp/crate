#include "CrateAtomics.h"

#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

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

struct CrateAtomicDoubles {
    size_t count;
    _Atomic(uint64_t) values[];
};

CrateAtomicDoubles *crate_atomic_doubles_create(size_t count) {
    CrateAtomicDoubles *doubles = malloc(sizeof(CrateAtomicDoubles) + count * sizeof(_Atomic(uint64_t)));
    if (doubles == NULL) abort();
    doubles->count = count;
    for (size_t index = 0; index < count; index++) atomic_init(&doubles->values[index], 0);
    return doubles;
}

void crate_atomic_doubles_destroy(CrateAtomicDoubles *doubles) {
    free(doubles);
}

size_t crate_atomic_doubles_count(const CrateAtomicDoubles *doubles) {
    return doubles->count;
}

void crate_atomic_doubles_write(CrateAtomicDoubles *doubles, size_t offset, const double *values, size_t count) {
    if (offset > doubles->count || count > doubles->count - offset) abort();
    atomic_thread_fence(memory_order_release);
    for (size_t index = 0; index < count; index++) {
        uint64_t bits;
        memcpy(&bits, &values[index], sizeof bits);
        atomic_store_explicit(&doubles->values[offset + index], bits, memory_order_relaxed);
    }
}

void crate_atomic_doubles_read(const CrateAtomicDoubles *doubles, size_t offset, double *out, size_t count) {
    if (offset > doubles->count || count > doubles->count - offset) return;
    CrateAtomicDoubles *shared = (CrateAtomicDoubles *)doubles;
    for (size_t index = 0; index < count; index++) {
        uint64_t bits = atomic_load_explicit(&shared->values[offset + index], memory_order_relaxed);
        memcpy(&out[index], &bits, sizeof bits);
    }
    atomic_thread_fence(memory_order_acquire);
}
