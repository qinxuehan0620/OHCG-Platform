// Keep the visual model independent of ArkWeb and the form provider.
export class DisplayItem {
  name: string = '';
  type: string = '';
  x: string = '0%';
  y: string = '0%';
  w: string = '100%';
  h: string = '100%';
  value: string = '';
  status: string = '';
  color: string = '#2358BA';
  background: string = '#EFF4FC';
  percent: number = 0;
  compact: boolean = false;
  plotWidth: number = 0;
  points: number[][] = [];
}

export class DisplayCard {
  title: string = 'OHCG 桌面卡片';
  version: string = '';
  sampleTime: string = '';
  items: DisplayItem[] = [];
}

export interface WidgetComponent {
  name: string;
  type: string;
  x: number;
  y: number;
  w: number;
  h: number;
  unit: string;
  min: number;
  max: number;
  decimals: number;
  rate: number;
  alarm: boolean;
  level: number;
  low: number;
  high: number;
  debounceMs: number;
}

export interface WidgetConfig {
  title: string;
  version: string;
  origin: number;
  components: WidgetComponent[];
}

function sampleRange(component: WidgetComponent, tick: number): number {
  return 0.5 + 0.35 * Math.sin(Math.floor(tick * component.rate / 5) / 6);
}

function sampleValue(component: WidgetComponent, tick: number): number {
  return component.min + (component.max - component.min) * sampleRange(component, tick);
}

// The editor advances one simulation tick every 200 ms. Look back only as far
// as needed to tell if the lamp has remained outside the same threshold.
function lampConfirmed(component: WidgetComponent, tick: number, above: boolean): boolean {
  const ticks = Math.ceil(component.debounceMs / 200);
  if (tick < ticks) return false;
  for (let n = 1; n <= Math.min(ticks, 200); n++) {
    const v = sampleValue(component, tick - n);
    if (above ? v <= component.high : v >= component.low) return false;
  }
  return true;
}

export function renderDesktop(config: WidgetConfig, now: number): DisplayCard {
  const card = new DisplayCard();
  card.title = config.title;
  card.version = config.version;
  const time = new Date(now);
  card.sampleTime = [time.getHours(), time.getMinutes(), time.getSeconds()]
    .map((n: number) => n.toString().padStart(2, '0')).join(':');
  const tick = Math.max(0, Math.floor((now - config.origin) / 200));
  config.components.forEach((c: WidgetComponent) => {
    const item = new DisplayItem();
    item.name = c.name;
    item.type = c.type;
    item.x = c.x * 100 + '%';
    item.y = c.y * 100 + '%';
    item.w = c.w * 100 + '%';
    item.h = c.h * 100 + '%';
    item.compact = c.h < 0.35;
    const value = sampleValue(c, tick);
    item.value = value.toFixed(c.decimals) + (c.unit ? ' ' + c.unit : '');
    item.percent = Math.round(sampleRange(c, tick) * 100);
    const exceeded = c.alarm && (value < c.low || value > c.high);
    if (c.type === 'alarmLamp') {
      if (!c.alarm) {
        item.status = '未启用告警';
        item.color = '#64748B';
      } else if (!exceeded) {
        item.status = '正常';
        item.color = '#08764A';
      } else if (!lampConfirmed(c, tick, value > c.high)) {
        item.status = '越限确认中';
        item.color = '#64748B';
      } else {
        item.status = ['一级告警', '二级告警', '三级告警', '四级告警'][c.level - 1];
        item.color = ['#946900', '#B84709', '#C52D39', '#803DB2'][c.level - 1];
      }
    } else if (exceeded) {
      item.color = '#BC283B';
      item.background = '#FDECEE';
      item.name += c.w < 0.5 ? (value < c.low ? ' ↓' : ' ↑') : ' · 越限';
    }
    if (c.type === 'timelineCurve' && !item.compact) {
      item.plotWidth = Math.min(112, Math.floor(114 * c.w));
      for (let j = 0; j < 24; j++) item.points.push([j * item.plotWidth / 23, 5 + 3.7 * Math.sin(j / 3 + value)]);
    }
    card.items.push(item);
  });
  return card;
}
