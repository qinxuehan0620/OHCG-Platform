import { WidgetConfig } from './DesktopModel';

export const MAX_CARDS_PER_PROJECT: number = 10;

// Project cards are ordered slots in the editor. Renaming a card leaves its slot intact.
export interface DesktopProject {
  projectId: string;
  projectName: string;
  selected: number;
  target: string;
  cards: WidgetConfig[];
}

export interface WidgetBinding {
  id: string;
  number: number;
  projectId: string;
  index: number;
}

export interface TargetOption {
  id: string;
  number: number;
  title: string;
  projectName: string;
}

export function attachWidget(slots: WidgetBinding[], id: string): WidgetBinding {
  let number = 1;
  while (slots.some((s: WidgetBinding) => s.number === number)) number++;
  const slot: WidgetBinding = { id: id, number: number, projectId: '', index: 0 };
  slots.push(slot);
  return slot;
}

// Fill unused designs before repeating a card. Keep explicit choices, including duplicates.
export function assignWidget(slots: WidgetBinding[], slot: WidgetBinding, project: DesktopProject): void {
  const used = slots.filter((s: WidgetBinding) => s !== slot && s.projectId === project.projectId);
  const free = project.cards.findIndex((c: WidgetConfig, i: number) =>
    !used.some((s: WidgetBinding) => s.index === i));
  slot.projectId = project.projectId;
  slot.index = used.length === 0 || free < 0 ? project.selected : free;
}

export function applyProject(slots: WidgetBinding[], project: DesktopProject): void {
  if (project.target) {
    const target = slots.find((s: WidgetBinding) => s.id === project.target);
    if (!target) throw new Error('桌面卡片已移除');
    target.projectId = project.projectId;
    target.index = project.selected;
  }
  slots.forEach((slot: WidgetBinding) => {
    if (!slot.projectId || (slot.projectId === project.projectId && slot.index >= project.cards.length)) {
      assignWidget(slots, slot, project);
    }
  });
}
