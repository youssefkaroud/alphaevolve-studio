package org.alphaevolve.studio.scores.service;

import java.util.Optional;
import java.util.function.BiFunction;
import java.util.function.Function;
import java.util.function.Supplier;
import org.alphaevolve.studio.scores.domain.LedgerException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Check-then-insert inside one transaction, projecting to the response before the
 * persistence context closes (open-in-view is disabled). If a concurrent first
 * insert wins the UNIQUE(idempotency_key) race, a fresh read transaction compares
 * digests: identical content replays; different content under the same key is 409.
 */
@Component
public class IdempotentWriter {
  public record Outcome<R>(R value, boolean replay) {}

  private final TransactionTemplate transactions;

  public IdempotentWriter(TransactionTemplate transactions) {
    this.transactions = transactions;
  }

  public <E, R> Outcome<R> write(
      String idempotencyKey,
      String recordDigest,
      Function<String, Optional<E>> findByKey,
      Function<E, String> storedDigest,
      Supplier<E> insertAndFlush,
      BiFunction<E, Boolean, R> projector) {
    try {
      Outcome<R> outcome = transactions.execute(status -> {
        Optional<E> existing = findByKey.apply(idempotencyKey);
        if (existing.isPresent()) {
          E found = existing.get();
          return settle(found, recordDigest, storedDigest, projector);
        }
        return new Outcome<>(projector.apply(insertAndFlush.get(), false), false);
      });
      if (outcome == null) {
        throw new IllegalStateException("Write transaction returned no result.");
      }
      return outcome;
    } catch (DataIntegrityViolationException violation) {
      Outcome<R> concurrent = transactions.execute(status -> findByKey.apply(idempotencyKey)
          .map(found -> settle(found, recordDigest, storedDigest, projector))
          .orElse(null));
      if (concurrent != null) {
        return concurrent;
      }
      throw LedgerException.invariant(
          "A database constraint rejected this record; check references, sizes, and domain bounds.");
    }
  }

  private static <E, R> Outcome<R> settle(
      E existing, String recordDigest, Function<E, String> storedDigest,
      BiFunction<E, Boolean, R> projector) {
    if (!storedDigest.apply(existing).equals(recordDigest)) {
      throw LedgerException.idempotencyConflict();
    }
    return new Outcome<>(projector.apply(existing, true), true);
  }
}
