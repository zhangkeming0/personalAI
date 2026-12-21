/**
 * cli-report — interactive Final Report dashboard widget for Hermes TUI.
 *
 * Install into $HERMES_HOME/tui-widgets/cli-report.mjs (auto hot-loads in ~300ms).
 * Open with `/cli-report`:
 *   Up/Down select report · Enter inspect KPIs & Unicode hbars · r reload · Esc/q close
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

function reportDir() {
  if (process.env.CLI_REPORT_DIR && process.env.CLI_REPORT_DIR.trim()) {
    return process.env.CLI_REPORT_DIR.trim();
  }
  const xdg = process.env.XDG_STATE_HOME && process.env.XDG_STATE_HOME.trim()
    ? process.env.XDG_STATE_HOME.trim()
    : path.join(os.homedir(), '.local', 'state');
  return path.join(xdg, 'cli-report', 'reports');
}

function loadReports() {
  const idx = path.join(reportDir(), 'index.json');
  try {
    const data = JSON.parse(fs.readFileSync(idx, 'utf8'));
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

export default function register(sdk) {
  const { Box, Dialog, Overlay, Text, defineWidgetApp, h, hbars } = sdk;

  function statusColor(status, t) {
    const s = String(status || '').toUpperCase();
    if (s === 'DONE') return t.color.statusGood || t.color.ok || t.color.primary;
    if (s === 'BLOCKED') return t.color.error || t.color.statusBad || t.color.primary;
    if (s === 'PARTIAL' || s === 'NEEDS_DECISION') return t.color.warn || t.color.statusWarn || t.color.primary;
    return t.color.muted;
  }

  function listView(state, t) {
    if (!state.items.length) {
      return [
        h(Text, { key: 'empty', color: t.color.muted },
          'No published reports yet. Run `render_html.py --serve` to publish.')
      ];
    }
    return state.items.slice(0, 10).map((item, idx) => {
      const sel = idx === state.selected;
      const prefix = sel ? '>' : ' ';
      const st = `[${String(item.status || 'INFO').slice(0, 14)}]`.padEnd(16);
      const title = String(item.title || item.slug || '').slice(0, 38).padEnd(38);
      const ts = String(item.published_at || '').slice(5, 16);
      return h(Text, { key: item.slug || String(idx), color: sel ? t.color.primary : t.color.text },
        `${prefix} ${st} ${title} ${ts}`);
    });
  }

  function detailView(state, t) {
    const item = state.items[state.selected];
    if (!item) return h(Text, { color: t.color.muted }, 'No report selected.');
    const bars = Array.isArray(item.bars) ? item.bars.slice(0, 6) : [];
    const values = bars.map((b) => Math.abs(Number(b.value || 0)));
    const renderedBars = values.length ? hbars(values, 22) : [];
    const nodes = [
      h(Text, { key: 'st', bold: true, color: statusColor(item.status, t) },
        `[${item.status || 'INFO'}] ${item.title || item.slug}`),
      h(Text, { key: 'url', color: t.color.primary }, `Preview (Ctrl+Click): ${item.url || item.file}`),
    ];
    if (Array.isArray(item.metrics) && item.metrics.length) {
      nodes.push(h(Text, { key: 'kpi', color: t.color.label }, `KPI: ${item.metrics.join(' | ')}`));
    }
    if (bars.length) {
      nodes.push(h(Text, { key: 'bh', bold: true, color: t.color.muted }, 'Numeric Breakdown:'));
      bars.forEach((b, i) => {
        const lbl = String(b.label || '').slice(0, 22).padEnd(22);
        const delta = b.delta ? ` (${b.delta})` : '';
        nodes.push(h(Text, { key: `b${i}`, color: t.color.text },
          `  ${lbl} ${renderedBars[i]} ${b.value}${delta}`));
      });
    }
    nodes.push(h(Text, { key: 'hint', color: t.color.muted }, 'Esc: back · r: reload · q: close'));
    return h(Box, { flexDirection: 'column' }, ...nodes);
  }

  defineWidgetApp({
    id: 'cli-report',
    help: 'CLI final reports dashboard: Up/Down select, Enter detail & Unicode bars, r reload, Esc close',
    mode: 'modal',

    init() {
      return { items: loadReports(), selected: 0, view: 'list' };
    },

    reduce(state, { ch, key }) {
      if (ch === 'r') {
        return { ...state, items: loadReports(), selected: 0 };
      }
      if (state.view === 'detail') {
        if (key.escape) return { ...state, view: 'list' };
        if (ch === 'q') return null;
        return state;
      }
      if (key.escape || ch === 'q') return null;
      if (!state.items.length) return state;
      if (key.upArrow || ch === 'k') {
        return { ...state, selected: (state.selected - 1 + state.items.length) % state.items.length };
      }
      if (key.downArrow || ch === 'j') {
        return { ...state, selected: (state.selected + 1) % state.items.length };
      }
      if (key.return || ch === ' ') {
        return { ...state, view: 'detail' };
      }
      return state;
    },

    render({ state, t }) {
      return h(Overlay, null,
        h(Dialog, { width: 72 },
          h(Text, { bold: true, color: t.color.label }, 'CLI Report Hub — Recent Completion Reports'),
          state.view === 'detail'
            ? detailView(state, t)
            : h(Box, { flexDirection: 'column' },
                ...listView(state, t),
                h(Text, { color: t.color.muted }, '↑/↓ select · Enter details · r reload · Esc close'))));
    },
  });
}
