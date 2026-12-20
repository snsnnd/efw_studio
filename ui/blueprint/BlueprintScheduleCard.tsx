import type { V2Check, V2PlanModuleInit, V2PlanTask } from '../types';

interface Props { checked: V2Check | null }

function asNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function modulesOf(checked: V2Check): { order: string[]; entries: V2PlanModuleInit[] } {
  const initialization = checked.plan?.initialization;
  const entries = Array.isArray(initialization?.modules) ? initialization.modules : [];
  const order = Array.isArray(initialization?.module_order) && initialization.module_order.length
    ? initialization.module_order
    : entries.map((entry) => entry.module);
  return { order, entries };
}

/** 初始化顺序来自计划里的 module_order / binding_order / task_init，不是画布布局。 */
export function BlueprintInitializationCard({ checked }: Props) {
  if (!checked?.plan) return null;
  const { order, entries } = modulesOf(checked);
  const byModule = new Map(entries.map((entry) => [entry.module, entry]));
  const shutdown = Array.isArray(checked.plan.shutdown) ? checked.plan.shutdown : [];
  if (order.length === 0) return <p className="v2-hint">计划里没有模块。</p>;
  return (
    <div className="bp-schedule" data-id="v2-init-order">
      <p className="bp-note">模块按 init_after 拓扑；模块内按连接依赖，平局按节点 ID。布局不影响顺序。</p>
      <ol className="bp-schedule-list">
        {order.map((module, index) => {
          const entry = byModule.get(module);
          const bindings = entry?.binding_order ?? [];
          const taskInit = entry?.task_init?.id;
          return (
            <li key={module} className="bp-schedule-module">
              <span className="bp-schedule-index">{index + 1}</span>
              <div className="bp-schedule-body">
                <b>{module}</b>
                {bindings.length > 0 ? (
                  <div className="bp-schedule-chain" aria-label={`${module} 绑定初始化顺序`}>
                    {bindings.map((node, position) => (
                      <span key={node}>
                        {position > 0 && <span className="bp-schedule-arrow">→</span>}
                        <code>{node}</code>
                      </span>
                    ))}
                  </div>
                ) : <small>没有需要绑定的组件</small>}
                {taskInit && <small>启动链 <code>{taskInit}</code></small>}
              </div>
            </li>
          );
        })}
      </ol>
      {shutdown.length > 0 && (
        <details className="bp-schedule-shutdown">
          <summary>停机顺序 · {shutdown.length} 步（反向）</summary>
          <div className="bp-schedule-chain">
            {shutdown.map((item, index) => (
              <span key={item}>
                {index > 0 && <span className="bp-schedule-arrow">→</span>}
                <code>{item}</code>
              </span>
            ))}
          </div>
        </details>
      )}
    </div>
  );
}

function taskPeriod(task: V2PlanTask): string {
  if (task.id.startsWith('init/')) return '启动时一次';
  const config = task.config ?? {};
  const period = asNumber(config.period_ms);
  if (period === null) return '未设置周期';
  return `每 ${period} ms`;
}

/** 任务周期是计划的 tasks[].config；这里只展示，不重新推导执行语义。 */
export function BlueprintTaskPeriodCard({ checked }: Props) {
  if (!checked?.plan) return null;
  const tasks = Array.isArray(checked.plan.tasks) ? checked.plan.tasks : [];
  if (tasks.length === 0) return <p className="v2-hint">计划里没有 tick 任务。</p>;
  return (
    <div className="bp-schedule" data-id="v2-task-periods">
      {tasks.map((task) => {
        const config = task.config ?? {};
        const deadline = asNumber(config.deadline_ms);
        const budget = asNumber(config.budget_us);
        const steps = Array.isArray(task.steps) ? task.steps.length : 0;
        return (
          <div key={task.id} className="bp-task-row">
            <div className="bp-task-head">
              <code>{task.id}</code>
              <span className="bp-task-period">{taskPeriod(task)}</span>
            </div>
            <div className="bp-task-meta">
              {task.module && <span>模块 {task.module}</span>}
              {deadline !== null && <span>截止 {deadline} ms</span>}
              {budget !== null && <span>预算 {budget} µs</span>}
              <span>{steps} 步</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}
