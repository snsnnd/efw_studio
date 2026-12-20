import type { V2Commit, V2Preview } from '../types';
import type { GeneratedFileDiff } from './useGeneratedDiff';

interface Props {
  preview: V2Preview | null;
  commit: V2Commit | null;
  diffs?: Record<string, GeneratedFileDiff>;
}

function statusLabel(diff: GeneratedFileDiff | undefined): string {
  if (!diff) return '';
  if (!diff.exists) return '新文件';
  if (!diff.changed) return '未变化';
  return `+${diff.added} / −${diff.removed}`;
}

export function BlueprintGenerationCard({ preview, commit, diffs = {} }: Props) {
  return (
    <>
      {preview?.ok && (
        <ul className="v2-files" data-id="v2-files">
          {preview.files.map((file) => {
            const diff = diffs[file.name];
            return (
              <li key={file.name} data-id={`v2-preview-file-${file.name}`}>
                <code>{file.name}</code>
                <span className={`v2-diff${diff && diff.changed ? ' is-changed' : ''}${diff && !diff.exists ? ' is-new' : ''}`}>
                  {statusLabel(diff)}
                </span>
                <span>{file.sha256.slice(0, 12)}…</span>
              </li>
            );
          })}
        </ul>
      )}
      {commit?.ok && (
        <p className="v2-counts" data-id="v2-committed">
          已写入 {commit.files.length} 个文件：{commit.files.map((file) => file.name).join('、')}
        </p>
      )}
    </>
  );
}
