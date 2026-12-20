import type { ComponentProps } from 'react';
import { V2Canvas } from '../components/V2Canvas';

export function BlueprintWorkspace(props: ComponentProps<typeof V2Canvas>) {
  return <div className="v2-page" data-id="v2-plan-panel"><V2Canvas {...props} /></div>;
}
