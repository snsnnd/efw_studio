// 当前挂载的 Monaco 编辑器实例：菜单栏/快捷键的编辑类命令经由这里下发给活动编辑器。
// 只声明用得到的最小接口，避免把 monaco 类型拉进入口 chunk。
export interface MiniEditor {
  trigger: (source: string, handlerId: string, payload?: unknown) => void;
  focus: () => void;
}

let active: MiniEditor | null = null;

export function setActiveEditor(editor: MiniEditor | null): void {
  active = editor;
}

export function getActiveEditor(): MiniEditor | null {
  return active;
}
