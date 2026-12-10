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
// Whatever happens, the Markdown report is written: a failure in the browser
// is reported there, because CI readers see the pull-request comment and not
// the job log.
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

const states = [];
let engine = 'axe-core';
let stage = 'launching the browser';
let failure = null;
let browser;

async function scan(page, name) {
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
    incomplete: results.incomplete.map((item) => ({
      id: item.id,
      help: item.help,
      nodes: item.nodes.length,
      targets: item.nodes.slice(0, 15).map((node) => node.target.join(' ')),
    })),
  });
  console.log(`scanned: ${name} (${results.violations.length} violation kinds, ${results.incomplete.length} undecided)`);
}

try {
  browser = await chromium.launch();
  // axe-core's Playwright integration needs a page from an explicit context.
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();

  stage = 'loading the page';
  await page.goto(base, { waitUntil: 'networkidle' });
  await scan(page, 'loaded page');

  stage = 'running a context preview';
  await page.fill('#objective', 'Reduce median latency while keeping the output identical.');
  await page.fill('#context', 'A repeated paragraph.\n\nA repeated paragraph.\n\nA different note.');
  await page.click('#request-form button[type="submit"]');
  await page.waitForFunction(
    (settled) => settled.test(document.querySelector('#preview-state').textContent.trim()),
    SETTLED_PREVIEW,
  );
  await scan(page, 'after a context preview');

  stage = 'checking the evaluation gate';
  await page.fill('#evaluation-name', 'interval_scheduling_qaoa');
  await page.fill('#task-contract', 'The output must stay byte-for-byte identical.');
  await page.fill('#program', 'def solve(data):\n    return data\n');
  await page.fill('#evaluator', 'Score = fraction of cases that pass.');
  await page.click('#evaluation-form button[type="submit"]');
  await page.waitForFunction(
    (initial) => document.querySelector('#activity').textContent.trim() !== initial,
    INITIAL_ACTIVITY,
  );
  await scan(page, 'after an evaluation-gate check');

  stage = 'scanning at a narrow viewport';
  await page.setViewportSize({ width: 360, height: 800 });
  await scan(page, 'narrow viewport (360 px)');
} catch (error) {
  failure = error;
  console.error(`scan failed while ${stage}: ${error.stack ?? error}`);
} finally {
  if (browser) {
    await browser.close().catch(() => {});
  }
}

const violations = states.flatMap((state) => state.violations.map((violation) => ({ state: state.name, ...violation })));
const undecided = states.flatMap((state) => state.incomplete.map((item) => ({ state: state.name, ...item })));
writeFileSync(
  reportPath,
  `${JSON.stringify({ base, engine, tags: TAGS, states, violations: violations.length, undecided: undecided.length, failure: failure ? String(failure.stack ?? failure) : null }, null, 2)}\n`,
);

const verdict = failure ? 'scan failed' : violations.length ? `${violations.length} violation kinds` : 'no violations';
const lines = [`### axe-core scan: ${verdict}`, '', `${engine}, tags ${TAGS.join(', ')}, against \`${base}\`.`, ''];
if (failure) {
  lines.push(`The scan stopped while ${stage}:`, '', '```', String(failure.stack ?? failure).slice(0, 2000), '```', '');
}
if (states.length) {
  lines.push('| state | violation kinds | rules passed | undecided |', '| :--- | ---: | ---: | ---: |');
  for (const state of states) {
    lines.push(`| ${state.name} | ${state.violations.length} | ${state.passes} | ${state.incomplete.length} |`);
  }
  lines.push('');
}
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
    for (const target of item.targets) {
      lines.push(`  - \`${target}\``);
    }
  }
  lines.push('');
}
const markdown = lines.join('\n');
writeFileSync(markdownPath, markdown);
console.log(markdown);

if (failure || violations.length) {
  process.exit(1);
}
