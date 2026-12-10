// Scans the local workbench with axe-core and fails on WCAG 2.1 A/AA violations.
//
// The page is scanned in four states, because the interesting markup appears
// only after an action: the loaded page, after a context preview (which fills
// the estimate, enables the fallback choice and the download button, and lists
// removed blocks), after an evaluation-gate check (which writes the API's
// answer into the activity panel), and at a narrow viewport.
//
//   STUDIO_URL      page to scan          (default http://127.0.0.1:8765/)
//   A11Y_REPORT     JSON report path      (default axe-report.json)
//   A11Y_MARKDOWN   Markdown report path  (default axe-report.md)
//
// CI only: it needs a Chromium that Playwright downloads. The static checks
// that run without a browser are in tests/test_web_accessibility.py.
import { writeFileSync } from 'node:fs';
import AxeBuilder from '@axe-core/playwright';
import { chromium } from 'playwright';

const base = process.env.STUDIO_URL ?? 'http://127.0.0.1:8765/';
const reportPath = process.env.A11Y_REPORT ?? 'axe-report.json';
const markdownPath = process.env.A11Y_MARKDOWN ?? 'axe-report.md';
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
const SETTLED_PREVIEW = /^(Preview ready|No duplicates found|Preview failed)$/;
const INITIAL_ACTIVITY = 'Ready. Previews and scaffolding stay on this machine; model execution is disabled here.';

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
await page.goto(base, { waitUntil: 'networkidle' });

const states = [];
let engine = 'axe-core';

async function scan(name) {
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  engine = `${results.testEngine.name} ${results.testEngine.version}`;
  states.push({
    name,
    url: page.url(),
    passes: results.passes.length,
    violations: results.violations.map((violation) => ({
      id: violation.id,
      impact: violation.impact,
      help: violation.help,
      url: violation.helpUrl,
      nodes: violation.nodes.map((node) => ({
        target: node.target.join(' '),
        summary: (node.failureSummary ?? '').replace(/\s+/g, ' ').trim(),
        html: node.html.slice(0, 300),
      })),
    })),
    // Rules axe could not decide. Reported, never failed: they need a person.
    incomplete: results.incomplete.map((item) => ({ id: item.id, help: item.help, nodes: item.nodes.length })),
  });
  console.log(`scanned: ${name} (${results.violations.length} violation kinds, ${results.incomplete.length} undecided)`);
}

await scan('loaded page');

await page.fill('#objective', 'Reduce median latency while keeping the output identical.');
await page.fill('#context', 'A repeated paragraph.\n\nA repeated paragraph.\n\nA different note.');
await page.click('#request-form button[type="submit"]');
await page.waitForFunction(
  (settled) => settled.test(document.querySelector('#preview-state').textContent.trim()),
  SETTLED_PREVIEW,
);
await scan('after a context preview');

await page.fill('#evaluation-name', 'interval_scheduling_qaoa');
await page.click('#evaluation-form button[type="submit"]');
await page.waitForFunction(
  (initial) => document.querySelector('#activity').textContent.trim() !== initial,
  INITIAL_ACTIVITY,
);
await scan('after an evaluation-gate check');

await page.setViewportSize({ width: 360, height: 800 });
await scan('narrow viewport (360 px)');

await browser.close();

const violations = states.flatMap((state) => state.violations.map((violation) => ({ state: state.name, ...violation })));
const undecided = states.flatMap((state) => state.incomplete.map((item) => ({ state: state.name, ...item })));
const report = { base, engine, tags: TAGS, states, violations: violations.length, undecided: undecided.length };
writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`);

const lines = [
  `### axe-core scan: ${violations.length ? `${violations.length} violation kinds` : 'no violations'}`,
  '',
  `${engine}, tags ${TAGS.join(', ')}, against \`${base}\`.`,
  '',
  '| state | violation kinds | rules passed | undecided |',
  '| :--- | ---: | ---: | ---: |',
  ...states.map(
    (state) => `| ${state.name} | ${state.violations.length} | ${state.passes} | ${state.incomplete.length} |`,
  ),
  '',
];
for (const state of states) {
  for (const violation of state.violations) {
    lines.push(`#### ${state.name}: ${violation.id} (${violation.impact ?? 'no impact'})`, '', violation.help, '');
    for (const node of violation.nodes.slice(0, 12)) {
      lines.push(`- \`${node.target}\` — ${node.summary || node.html}`);
    }
    if (violation.nodes.length > 12) {
      lines.push(`- … and ${violation.nodes.length - 12} more nodes`);
    }
    lines.push('');
  }
}
if (undecided.length) {
  lines.push('#### Undecided (needs a person; not a failure)', '');
  for (const item of undecided) {
    lines.push(`- ${item.state}: ${item.id} — ${item.help} (${item.nodes} node(s))`);
  }
  lines.push('');
}
const markdown = lines.join('\n');
writeFileSync(markdownPath, markdown);
console.log(markdown);

if (violations.length) {
  console.error(`axe-core found ${violations.length} violation kinds.`);
  process.exit(1);
}
