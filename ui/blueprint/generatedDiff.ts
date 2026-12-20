export interface LineDiff {
  added: number;
  removed: number;
  changed: boolean;
}

const MAX_CELLS = 1_000_000;

function splitLines(value: string): string[] {
  if (!value) return [];
  return value.replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n');
}

/** Compact line summary for preview-vs-disk; falls back to changed counts for huge files. */
export function summarizeLines(existing: string | null, next: string): LineDiff {
  if (existing === null) {
    return { added: splitLines(next).length, removed: 0, changed: true };
  }

  const left = splitLines(existing);
  const right = splitLines(next);
  if (left.length === right.length && left.every((line, index) => line === right[index])) {
    return { added: 0, removed: 0, changed: false };
  }
  if (left.length * right.length > MAX_CELLS) {
    return { added: Math.max(0, right.length - left.length), removed: Math.max(0, left.length - right.length), changed: true };
  }

  // LCS length table over line counts.
  const table: number[][] = Array.from({ length: left.length + 1 }, () => new Array<number>(right.length + 1).fill(0));
  for (let i = 1; i <= left.length; i += 1) {
    for (let j = 1; j <= right.length; j += 1) {
      table[i][j] = left[i - 1] === right[j - 1]
        ? table[i - 1][j - 1] + 1
        : Math.max(table[i - 1][j], table[i][j - 1]);
    }
  }
  const common = table[left.length][right.length];
  return { added: right.length - common, removed: left.length - common, changed: true };
}
