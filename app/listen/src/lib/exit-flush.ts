type ExitFlusher = () => void | Promise<void>;

const flushers = new Set<ExitFlusher>();

export function registerExitFlusher(flusher: ExitFlusher): () => void {
  flushers.add(flusher);
  return () => {
    flushers.delete(flusher);
  };
}

export async function runExitFlushers(timeoutMs: number): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, timeoutMs);
  });
  const flushed = Promise.allSettled(
    [...flushers].map(async (flusher) => flusher()),
  );
  try {
    await Promise.race([flushed, deadline]);
  } finally {
    clearTimeout(timer);
  }
}
