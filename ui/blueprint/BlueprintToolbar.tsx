import type { V2Check, V2Preview } from '../types';

interface Props {
  busy: boolean;
  checked: V2Check | null;
  preview: V2Preview | null;
  onCheck: () => void;
  onPreview: () => void;
  onCommit: () => void;
}

export function BlueprintToolbar({ busy, checked, preview, onCheck, onPreview, onCommit }: Props) {
  return (
    <div className="v2-actions">
      <button className="btn" data-id="v2-check" disabled={busy} onClick={onCheck}>检查蓝图</button>
      <button className="btn" data-id="v2-preview" disabled={busy || !checked?.ok} onClick={onPreview}>生成预览</button>
      <button className="btn primary" data-id="v2-commit" disabled={busy || !preview?.ok} onClick={onCommit}>提交生成</button>
    </div>
  );
}
