// 与服务通信的唯一入口：浏览器开发时走 HTTP/SSE，Electron 里走 preload IPC。
// 两种传输必须暴露相同的结构化错误和超时语义。

interface ElectronBridge {
  call: (method: string, params: Record<string, unknown>) => Promise<unknown>;
  onEvent: (fn: (msg: { event: string; [k: string]: unknown }) => void) => () => void;
  pickDirectory?: () => Promise<string | null>;
}

type RpcEnvelope = { result?: unknown; error?: { code?: unknown; message?: unknown } };
type RpcEvent = { event: string; [key: string]: unknown };

const bridge = (): ElectronBridge | null =>
  typeof window !== 'undefined' && 'efw' in window ? (window as unknown as { efw: ElectronBridge }).efw : null;

export const isDesktop = () => bridge() !== null;

export class RpcError extends Error {
  constructor(public readonly code: string, message: string) {
    super(message);
    this.name = 'RpcError';
  }
}

/** 后端卡死或退出时，所有 transport 都必须停止等待。 */
export const TIMEOUT_MS = 120000;

function asRpcError(error: unknown, fallback = '后端请求失败'): RpcError {
  if (error instanceof RpcError) return error;
  if (error && typeof error === 'object') {
    const raw = error as { code?: unknown; message?: unknown };
    if (typeof raw.code === 'string' && typeof raw.message === 'string') return new RpcError(raw.code, raw.message);
  }
  return new RpcError('BACKEND', error instanceof Error ? error.message : fallback);
}

function protocolError(message: string): RpcError {
  return new RpcError('PROTOCOL', message);
}

function withTimeout<T>(request: Promise<T>, method: string, timeoutMs: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      reject(new RpcError('TIMEOUT', `${method} 超时 ${Math.round(timeoutMs / 1000)} 秒没有响应`));
    }, timeoutMs);
    request.then((value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(value);
    }, (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(asRpcError(error));
    });
  });
}

function parseEnvelope(value: unknown, method: string): unknown {
  if (!value || typeof value !== 'object') throw protocolError(`${method} 返回了无效响应`);
  const envelope = value as RpcEnvelope;
  if (envelope.error !== undefined) {
    if (!envelope.error || typeof envelope.error !== 'object'
      || typeof envelope.error.code !== 'string' || typeof envelope.error.message !== 'string') {
      throw protocolError(`${method} 返回了无效错误对象`);
    }
    throw new RpcError(envelope.error.code, envelope.error.message);
  }
  if (!Object.prototype.hasOwnProperty.call(envelope, 'result')) {
    throw protocolError(`${method} 响应缺少 result`);
  }
  return envelope.result;
}

export async function call<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = TIMEOUT_MS): Promise<T> {
  const ipc = bridge();
  if (ipc) {
    const result = await withTimeout(Promise.resolve().then(() => ipc.call(method, params)), method, timeoutMs);
    // Electron main process returns the result directly, not an HTTP envelope.
    return result as T;
  }

  const request = (async () => {
    let response: Response;
    try {
      response = await fetch('/rpc', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ method, params }),
      });
    } catch (error) {
      throw new RpcError('NETWORK', `无法连接后端服务：${error instanceof Error ? error.message : String(error)}`);
    }
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      throw protocolError(`${method} 返回了非 JSON 响应`);
    }
    if (!response.ok) {
      // HTTP errors still use the same structured RPC envelope when available.
      try { return parseEnvelope(body, method); }
      catch (error) { throw error instanceof RpcError ? error : new RpcError('HTTP', `HTTP ${response.status}`); }
    }
    return parseEnvelope(body, method);
  })();
  return withTimeout(request, method, timeoutMs) as Promise<T>;
}

export function onEvent(
  fn: (event: RpcEvent) => void,
  onError?: (error: RpcError) => void,
): () => void {
  const ipc = bridge();
  if (ipc) {
    return ipc.onEvent((value) => {
      if (!value || typeof value !== 'object' || typeof value.event !== 'string') {
        onError?.(protocolError('Electron 返回了无效事件'));
        return;
      }
      fn(value);
    });
  }
  const es = new EventSource('/events');
  es.onmessage = (event) => {
    try {
      const value = JSON.parse(event.data) as unknown;
      if (!value || typeof value !== 'object' || typeof (value as { event?: unknown }).event !== 'string') {
        throw protocolError('SSE 返回了无效事件');
      }
      fn(value as RpcEvent);
    } catch (error) {
      onError?.(error instanceof RpcError ? error : protocolError('SSE 返回了无效 JSON'));
    }
  };
  return () => es.close();
}

export async function pickDirectory(): Promise<string | null> {
  const ipc = bridge();
  if (!ipc || !ipc.pickDirectory) return null;
  return ipc.pickDirectory();
}
