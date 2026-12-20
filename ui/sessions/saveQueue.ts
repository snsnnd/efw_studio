import { RpcError } from '../rpc';

/** Per-key serialized writes. A failed write does not poison the next one. */
export class SaveQueue {
  private readonly pending = new Map<string, Promise<void>>();

  enqueue<T>(key: string, task: () => Promise<T>): Promise<T> {
    const previous = this.pending.get(key) ?? Promise.resolve();
    const run = previous.catch(() => undefined).then(task);
    const settled = run.then(() => undefined, () => undefined);
    this.pending.set(key, settled);
    void settled.finally(() => {
      if (this.pending.get(key) === settled) this.pending.delete(key);
    });
    return run;
  }

  has(key: string): boolean {
    return this.pending.has(key);
  }

  clear(): void {
    this.pending.clear();
  }
}

export function rpcMessage(error: unknown): string {
  if (error instanceof RpcError) return error.message;
  return error instanceof Error ? error.message : String(error);
}
