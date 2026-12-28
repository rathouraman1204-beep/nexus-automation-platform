import { create } from "zustand";
import type { WorkflowDefinition, WorkflowNode } from "../types";

type Snapshot = WorkflowDefinition;

type StudioState = {
  definition: WorkflowDefinition | null;
  selectedIds: string[];
  past: Snapshot[];
  future: Snapshot[];
  clipboard: WorkflowNode[];
  load: (definition: WorkflowDefinition) => void;
  setDefinition: (definition: WorkflowDefinition, record?: boolean) => void;
  select: (ids: string[]) => void;
  undo: () => void;
  redo: () => void;
  copy: () => void;
  paste: () => void;
};

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export const useStudio = create<StudioState>((set, get) => ({
  definition: null,
  selectedIds: [],
  past: [],
  future: [],
  clipboard: [],
  // Undo history belongs to one workflow, so opening another starts fresh.
  load: (definition) => set({ definition, selectedIds: [], past: [], future: [] }),
  setDefinition: (definition, record = true) => {
    const current = get().definition;
    set({
      definition,
      past: record && current ? [...get().past, clone(current)] : get().past,
      future: record ? [] : get().future,
    });
  },
  select: (ids) => {
    const current = get().selectedIds;
    if (current.length === ids.length && current.every((id, index) => id === ids[index])) return;
    set({ selectedIds: ids });
  },
  undo: () => {
    const { past, definition, future } = get();
    if (!definition || past.length === 0) return;
    const previous = past[past.length - 1];
    set({ definition: previous, past: past.slice(0, -1), future: [clone(definition), ...future] });
  },
  redo: () => {
    const { past, definition, future } = get();
    if (!definition || future.length === 0) return;
    const next = future[0];
    set({ definition: next, future: future.slice(1), past: [...past, clone(definition)] });
  },
  copy: () => {
    const { definition, selectedIds } = get();
    if (!definition) return;
    set({ clipboard: definition.nodes.filter((node) => selectedIds.includes(node.id)).map(clone) });
  },
  paste: () => {
    const { definition, clipboard } = get();
    if (!definition || clipboard.length === 0) return;
    const copies = clipboard.map((node) => ({
      ...clone(node),
      id: `${node.id}-${Math.random().toString(36).slice(2, 7)}`,
      position: { x: node.position.x + 40, y: node.position.y + 40 },
    }));
    get().setDefinition({ ...definition, nodes: [...definition.nodes, ...copies] });
  },
}));
