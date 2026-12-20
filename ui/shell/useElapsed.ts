import { useEffect, useState } from 'react';

/** Live elapsed seconds formatted for the status bar. */
export function useElapsed(startedAt: number | null): string {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (startedAt === null) return;
    const timer = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, [startedAt]);
  if (startedAt === null) return '0.0s';
  return `${((Math.max(0, now - startedAt)) / 1000).toFixed(1)}s`;
}
