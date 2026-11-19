export interface DraftState {
  content: string;
  rev: string;
  dirty: boolean;
}

/**
 * 保存响应到达时，保留请求期间用户新输入的内容。
 * revision 总是前进到服务端结果；只有内容与已保存内容一致时才清除 dirty。
 */
export function mergeSavedDraft(current: DraftState, saved: DraftState): DraftState {
  return {
    content: current.content,
    rev: saved.rev,
    dirty: current.content !== saved.content,
  };
}
