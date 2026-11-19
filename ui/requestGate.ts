/** 只接受最新一次异步请求的结果；关闭/切换项目时显式失效。 */
export interface LatestRequestGate {
  begin(): number;
  isCurrent(token: number): boolean;
  invalidate(): number;
}

export function createLatestRequestGate(): LatestRequestGate {
  let current = 0;
  return {
    begin: () => ++current,
    isCurrent: (token) => token === current,
    invalidate: () => ++current,
  };
}
