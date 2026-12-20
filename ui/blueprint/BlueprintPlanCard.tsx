import type { V2Check } from '../types';

interface Props { checked: V2Check | null }

export function BlueprintPlanCard({ checked }: Props) {
  if (!checked) return null;
  const resolved = checked.resolved ?? {};
  const count = (key: string) => Array.isArray(resolved[key]) ? (resolved[key] as unknown[]).length : 0;
  const taskOrder = checked.plan?.task_order ?? [];
  return (
    <>
      <div className="v2-stats" data-id="v2-stats">
        <span>tasks {taskOrder.length}</span>
        <span>nodes {count('nodes')}</span>
        <span>slots {count('slots')}</span>
        <span>topics {count('topics')}</span>
        <span>contexts {count('contexts')}</span>
      </div>
      <div className="v2-tasks" data-id="v2-task-order">
        {taskOrder.length === 0 ? <span className="v2-hint">没有可执行任务。</span> : taskOrder.map((id) => <code key={id}>{id}</code>)}
      </div>
    </>
  );
}
