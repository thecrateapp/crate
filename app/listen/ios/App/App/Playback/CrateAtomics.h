#ifndef CRATE_ATOMICS_H
#define CRATE_ATOMICS_H

#include <stdint.h>

/// A lock-free 64-bit word shared between the main actor and an audio render thread.
/// Allocate and free it off the render thread; load and store never lock or allocate.
typedef struct CrateAtomicWord CrateAtomicWord;

CrateAtomicWord *_Nonnull crate_atomic_word_create(uint64_t initial);
void crate_atomic_word_destroy(CrateAtomicWord *_Nonnull word);
uint64_t crate_atomic_word_load(const CrateAtomicWord *_Nonnull word);
void crate_atomic_word_store(CrateAtomicWord *_Nonnull word, uint64_t value);
uint64_t crate_atomic_word_increment(CrateAtomicWord *_Nonnull word);
int crate_atomic_word_is_lock_free(const CrateAtomicWord *_Nonnull word);

#endif
