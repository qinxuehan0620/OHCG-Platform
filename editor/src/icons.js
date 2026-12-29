import { h } from 'vue'

// Local SVG paths share the color of their label.
const paths = {
  工程管理: 'M2 7V5a1 1 0 0 1 1-1h6l3 3h9a1 1 0 0 1 1 1v11H2Z M2 10h20',
  协议导入: 'M14 3H5v18h14V8l-5-5v5h5 M12 18v-7m-3 3 3-3 3 3',
  装配画布: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  预览联调: 'M2 4h20v14H2z M8 21h8m-4-3v3 M5 11h4l2-4 3 8 2-4h3',
  save: 'M4 3h13l4 4v14H3V3z M8 3v6h8V3 M7 21v-8h10v8',
  undo: 'M9 4 3 10l6 6 M3 10h11q7 0 7 9',
  redo: 'M15 4l6 6-6 6 M21 10H10q-7 0-7 9',
  plus: 'M12 5v14M5 12h14',
  download: 'M12 3v12m-5-5 5 5 5-5 M3 15v5h18v-5',
  upload: 'M12 16V3M7 8l5-5 5 5M3 15v5h18v-5',
  check: 'm5 12 5 5L20 6',
  card: 'M3 4h18v16H3z M3 9h18 M9 9v11',
  valuePanel: 'M2 5h20v14H2z M6 11l2-2v6m4-5q4-3 5 0c1 2-4 3-5 5h6',
  gaugeDashboard: 'M3 18a10 10 0 1 1 18 0H3z M12 15l5-6M6 13h1m5-6v1',
  alarmLamp: 'M3 19h18v2H3z M6 19v-7a6 6 0 0 1 12 0v7 M12 1v2M3 4l2 2m16-2-2 2',
  alarmBar: 'M3 7h18v10H3z M9 7v10m6-10v10',
  timelineCurve: 'M3 3v17h18 M6 13l4-5 4 6 7-9',
  commandButton: 'M3 3l18 8-8 2-2 8z M13 13l7 7',
  statusItem: 'M8 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0M12 9h10M12 15h7',
  textFallback: 'M4 8V4h16v4 M12 4v16m-4 0h8',
  settings: 'M3 7h4m5 0h9M3 17h10m5 0h3 M12 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0 M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  theme: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 2v20a10 10 0 0 0 0-20Z',
}

export function UiIcon({ name }) {
  return h('svg', {
    class: 'icon', 'aria-hidden': 'true', width: 18, height: 18,
    viewBox: '0 0 24 24', stroke: 'currentColor', 'stroke-width': 1.8,
    'stroke-linecap': 'round', 'stroke-linejoin': 'round', fill: 'none'
  }, [h('path', { d: paths[name] })])
}
UiIcon.props = ['name']
