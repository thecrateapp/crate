#ifndef CRATE_ATOMICS_H
#define CRATE_ATOMICS_H

#include <stddef.h>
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

/// A fixed array of doubles shared the same way, for data that spans many words (the EQ
/// coefficients). Every element is a relaxed atomic, so a reader racing a writer never reads a
/// torn element; whole-set consistency comes from a generation word kept beside it:
/// - the writer calls `crate_atomic_doubles_write` on a slot readers are not taking, then
///   publishes that slot with `crate_atomic_word_store`;
/// - the reader loads the generation, calls `crate_atomic_doubles_read`, and keeps what it read
///   only if the generation is unchanged afterwards.
/// The write starts with a release fence and the read ends with an acquire fence, which order
/// the elements against those generation accesses.
typedef struct CrateAtomicDoubles CrateAtomicDoubles;

CrateAtomicDoubles *_Nonnull crate_atomic_doubles_create(size_t count);
void crate_atomic_doubles_destroy(CrateAtomicDoubles *_Nonnull doubles);
size_t crate_atomic_doubles_count(const CrateAtomicDoubles *_Nonnull doubles);
void crate_atomic_doubles_write(CrateAtomicDoubles *_Nonnull doubles, size_t offset, const double *_Nonnull values, size_t count);
void crate_atomic_doubles_read(const CrateAtomicDoubles *_Nonnull doubles, size_t offset, double *_Nonnull out, size_t count);

#endif
