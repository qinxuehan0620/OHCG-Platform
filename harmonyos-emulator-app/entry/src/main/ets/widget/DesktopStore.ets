import { preferences } from '@kit.ArkData';
import { fileIo } from '@kit.CoreFileKit';
import { common } from '@kit.AbilityKit';
import { formBindingData, formProvider } from '@kit.FormKit';
import { WidgetConfig, WidgetComponent } from './DesktopModel';

import { MAX_CARDS_PER_PROJECT, WidgetBinding, DesktopProject, TargetOption, applyProject, attachWidget, assignWidget } from './DesktopBindings';

class WidgetMessage {
  source: string = '';
  number: number = 0;
  total: number = 0;
  position: number = 0;
  sampledAt: number = Date.now();
}

function validConfig(card: WidgetConfig): boolean {
  if (typeof card.title !== 'string' || !card.title || typeof card.version !== 'string' ||
    !Number.isFinite(card.origin) || !Array.isArray(card.components) || card.components.length > 12) return false;
  return card.components.every((c: WidgetComponent) =>
    typeof c.name === 'string' && typeof c.type === 'string' && typeof c.unit === 'string' &&
    c.x >= 0 && c.y >= 0 && c.w > 0 && c.h > 0 && c.x + c.w <= 1.000001 && c.y + c.h <= 1.000001 &&
    Number.isFinite(c.min) && Number.isFinite(c.max) && c.min < c.max &&
    Number.isInteger(c.decimals) && c.decimals >= 0 && c.decimals <= 3 &&
    Number.isInteger(c.rate) && c.rate >= 1 && c.rate <= 5 &&
    (!c.alarm || (c.low < c.high && c.level >= 1 && c.level <= 4 && c.debounceMs >= 0)));
}

class DesktopState {
  slots: WidgetBinding[] = [];
  // Most recently synced project first. Keep other projects only while in use.
  projects: DesktopProject[] = [];
  legacy: string = '';
}

function projectFor(state: DesktopState, slot: WidgetBinding): DesktopProject | undefined {
  return state.projects.find((p: DesktopProject) => p.projectId === slot.projectId);
}

function remember(state: DesktopState, id: string): WidgetBinding {
  const existing = state.slots.find((s: WidgetBinding) => s.id === id);
  if (existing) return existing;
  const slot = attachWidget(state.slots, id);
  if (state.projects.length) assignWidget(state.slots, slot, state.projects[0]);
  return slot;
}

function messageFor(state: DesktopState, slot: WidgetBinding): WidgetMessage {
  const project = projectFor(state, slot);
  const message = new WidgetMessage();
  message.number = slot.number;
  if (project && project.cards[slot.index]) {
    message.source = JSON.stringify(project.cards[slot.index]);
    message.total = project.cards.length;
    message.position = slot.index + 1;
  } else {
    message.source = state.legacy;
  }
  return message;
}

export class DesktopStore {
  private context: common.Context;
  private path: string;
  constructor(context: common.Context) {
    this.context = context;
    this.path = context.getApplicationContext().filesDir + '/ohcg-widgets.json';
  }

  private migrate(): DesktopState {
    const p = preferences.getPreferencesSync(this.context, { name: 'ohcg-desktop' });
    const state = new DesktopState();
    state.legacy = p.getSync('snapshot', '') as string;
    const data = p.getSync('bindings', '') as string;
    if (data) {
      state.slots = JSON.parse(data) as WidgetBinding[];
    } else {
      const ids = JSON.parse(p.getSync('formIds', '[]') as string) as string[];
      ids.forEach((id: string) => attachWidget(state.slots, id));
    }
    const keys: string[] = [p.getSync('latest', '') as string];
    state.slots.forEach((s: WidgetBinding) => {
      if (s.projectId && !keys.includes(s.projectId)) keys.push(s.projectId);
    });
    keys.forEach((id: string) => {
      const raw = p.getSync('project.' + id, '') as string;
      if (raw) state.projects.push(JSON.parse(raw) as DesktopProject);
    });
    return state;
  }

  // ArkWeb and the form extension can outlive each other's Preferences cache.
  // Both read the same application file. Readers see only complete snapshots.
  private read(): DesktopState {
    if (!fileIo.accessSync(this.path)) return this.migrate();
    return JSON.parse(fileIo.readTextSync(this.path)) as DesktopState;
  }

  private change(edit: (state: DesktopState) => void): DesktopState {
    const lock = fileIo.openSync(this.path + '.lock', fileIo.OpenMode.CREATE | fileIo.OpenMode.READ_WRITE);
    try {
      lock.tryLock(true);
      const state = this.read();
      edit(state);
      state.projects = state.projects.filter((p: DesktopProject, i: number) =>
        i === 0 || state.slots.some((s: WidgetBinding) => s.projectId === p.projectId));
      const tmp = this.path + '.tmp';
      const file = fileIo.openSync(tmp, fileIo.OpenMode.CREATE | fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.TRUNC);
      try {
        fileIo.writeSync(file.fd, JSON.stringify(state));
      } finally {
        fileIo.closeSync(file);
      }
      fileIo.renameSync(tmp, this.path);
      return state;
    } finally {
      fileIo.closeSync(lock);
    }
  }

  remove(id: string): void {
    this.change((state: DesktopState) => {
      state.slots = state.slots.filter((s: WidgetBinding) => s.id !== id);
    });
  }

  listWidgets(): string {
    const state = this.read();
    const targets: TargetOption[] = [];
    state.slots.forEach((slot: WidgetBinding) => {
      const project = projectFor(state, slot);
      const option: TargetOption = {
        id: slot.id, number: slot.number, projectName: project ? project.projectName : '',
        title: project && project.cards[slot.index] ? project.cards[slot.index].title : ''
      };
      targets.push(option);
    });
    targets.sort((a: TargetOption, b: TargetOption) => a.number - b.number);
    return JSON.stringify(targets);
  }

  snapshot(id: string): WidgetMessage {
    let state = this.read();
    if (id && id !== '0' && !state.slots.some((s: WidgetBinding) => s.id === id)) {
      state = this.change((live: DesktopState) => { remember(live, id); });
    }
    return messageFor(state, remember(state, id));
  }

  next(id: string): void {
    const state = this.change((live: DesktopState) => {
      const slot = remember(live, id);
      const project = projectFor(live, slot);
      if (project) slot.index = (slot.index + 1) % project.cards.length;
    });
    this.send(id, messageFor(state, remember(state, id)));
  }

  private send(id: string, data: WidgetMessage): void {
    formProvider.updateForm(id, formBindingData.createFormBindingData(data))
      .catch((error: Error) => console.error('OHCG desktop update failed: ' + error.message));
  }

  update(id: string): void {
    this.send(id, this.snapshot(id));
  }

  refreshAll(): void {
    const state = this.read();
    state.slots.forEach((s: WidgetBinding) => this.send(s.id, messageFor(state, s)));
  }

  syncCard(payload: string): string {
    try {
      if (typeof payload !== 'string' || payload.length > 65536) throw new Error('卡片数据过大');
      const project = JSON.parse(payload) as DesktopProject;
      if (typeof project.projectId !== 'string' || !project.projectId || project.projectId.length > 80 ||
        typeof project.projectName !== 'string' || typeof project.target !== 'string' ||
        !Array.isArray(project.cards) || !project.cards.length || project.cards.length > MAX_CARDS_PER_PROJECT ||
        !project.cards.every(validConfig) || !Number.isInteger(project.selected) ||
        project.selected < 0 || project.selected >= project.cards.length) throw new Error('卡片格式无效');
      const state = this.change((live: DesktopState) => {
        applyProject(live.slots, project);
        live.projects = live.projects.filter((p: DesktopProject) => p.projectId !== project.projectId);
        live.projects.unshift(project);
        live.legacy = '';
      });
      const matched = state.slots.filter((s: WidgetBinding) => s.projectId === project.projectId);
      matched.forEach((s: WidgetBinding) => this.send(s.id, messageFor(state, s)));
      return JSON.stringify({ ok: true, count: matched.length });
    } catch (error) {
      console.error('OHCG sync failed: ' + JSON.stringify(error));
      return JSON.stringify({ ok: false, message: '请检查桌面卡片和参数配置后重试' });
    }
  }
}
