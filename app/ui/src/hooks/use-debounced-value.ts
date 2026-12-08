import { useEffect, useState } from "react";

export const SEARCH_DELAY_MS = 250;

/**
 * Follows `value` after it has stopped changing for `delayMs`, so a search
 * box does not send one request per keystroke. The first value is returned
 * at once.
 */
export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);

  return debounced;
}
