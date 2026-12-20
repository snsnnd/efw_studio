import { useEffect, useState } from 'react';
import { studioApi } from '../api/studioApi';
import type { V2Preview } from '../types';
import { summarizeLines, type LineDiff } from './generatedDiff';

export interface GeneratedFileDiff extends LineDiff {
  name: string;
  exists: boolean;
}

/** Display-only comparison of the preview payload with generated/ on disk. */
export function useGeneratedDiff(path: string, preview: V2Preview | null): Record<string, GeneratedFileDiff> {
  const [diffs, setDiffs] = useState<Record<string, GeneratedFileDiff>>({});
  const token = preview?.ok ? preview.token : null;

  useEffect(() => {
    if (!preview?.ok || !token) {
      setDiffs({});
      return;
    }
    let cancelled = false;
    void (async () => {
      const fileApi = studioApi.file;
      const entries = await Promise.all(preview.files.map(async (file) => {
        let existing: string | null = null;
        try {
          const data = await fileApi.read(path, file.name);
          existing = data.content;
        } catch {
          existing = null;
        }
        const summary = summarizeLines(existing, file.content);
        return [file.name, { name: file.name, exists: existing !== null, ...summary }] as const;
      }));
      if (!cancelled) setDiffs(Object.fromEntries(entries));
    })();
    return () => {
      cancelled = true;
    };
  }, [path, preview, token]);

  return diffs;
}
