import type { ComponentProps } from 'react';
import { BlueprintWorkspace } from '../blueprint/BlueprintWorkspace';

export function V2PlanPanel(props: ComponentProps<typeof BlueprintWorkspace>) {
  return <BlueprintWorkspace {...props} />;
}
