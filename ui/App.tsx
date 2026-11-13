import { lazy, Suspense } from 'react';
import { Welcome } from './pages/Welcome';
import { useStore } from './store';

// 编辑器（含 Monaco，约 2.5MB）懒加载：欢迎页秒开，打开项目后才拉编辑器代码。
const Editor = lazy(() => import('./pages/Editor'));

export function App() {
  const { project } = useStore();
  return project ? (
    <Suspense fallback={<div className="boot">正在载入编辑器…</div>}>
      <Editor key={project.path} project={project} />
    </Suspense>
  ) : (
    <Welcome />
  );
}
