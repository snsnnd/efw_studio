import { useCallback, useReducer } from 'react';

export interface CanvasSelection {
  nodes: string[];
  link: string | null;
}

type SelectionAction =
  | { type: 'clear' }
  | { type: 'nodes'; ids: string[] }
  | { type: 'toggle-node'; id: string }
  | { type: 'link'; id: string };

export function selectionReducer(state: CanvasSelection, action: SelectionAction): CanvasSelection {
  switch (action.type) {
    case 'clear':
      return { nodes: [], link: null };
    case 'nodes':
      return { nodes: [...action.ids], link: null };
    case 'toggle-node':
      return {
        nodes: state.nodes.includes(action.id)
          ? state.nodes.filter((id) => id !== action.id)
          : [...state.nodes, action.id],
        link: null,
      };
    case 'link':
      return { nodes: [], link: action.id };
  }
}

export function useCanvasSelection() {
  const [selection, dispatch] = useReducer(selectionReducer, { nodes: [], link: null });
  const clearSelection = useCallback(() => dispatch({ type: 'clear' }), []);
  const selectNodes = useCallback((ids: string[]) => dispatch({ type: 'nodes', ids }), []);
  const toggleNode = useCallback((id: string) => dispatch({ type: 'toggle-node', id }), []);
  const selectLink = useCallback((id: string) => dispatch({ type: 'link', id }), []);
  return { selection, clearSelection, selectNodes, toggleNode, selectLink };
}
