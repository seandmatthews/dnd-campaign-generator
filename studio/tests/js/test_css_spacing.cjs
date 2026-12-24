/* Source-text tests for the search-result spacing rules in
   static/style.css (ticket 96, pinning what ticket 86 landed unpinned).
   The minidom shim has no layout engine, so CSS cannot be DOM-tested —
   this pins the stylesheet text itself: the rules for .result-link,
   .missing-targets and .name-results must exist, carry the spacing
   properties, stay brace-balanced, and name classes the markup really
   emits. Whether the spacing LOOKS right is a browser question — the
   manual click-through recorded in ticket 96 covers that.
   Zero dependencies:  node studio/tests/js/test_css_spacing.cjs
   Run by run-tests.py's studio-js-css-spacing suite (skipped when node
   is absent). */

'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');

const STATIC = path.join(__dirname, '..', '..', 'static');
const css = fs.readFileSync(path.join(STATIC, 'style.css'), 'utf8');
const cssNoComments = css.replace(/\/\*[\s\S]*?\*\//g, '');

let failed = 0;
function ok(name, fn) {
  try { fn(); console.log(`  ${name}: OK`); }
  catch (e) { failed += 1; console.log(`  ${name}: FAIL ${e.message}`); }
}

// the body of `selector { ... }` — these rules are flat blocks, so a
// no-nested-braces match both finds them and proves them well-formed
function ruleBody(selectorRe, name) {
  const m = cssNoComments.match(new RegExp(selectorRe.source + '\\{([^{}]*)\\}'));
  assert.ok(m, `a flat rule for ${name} exists`);
  return m[1];
}

ok('.result-link is inline-block so it takes the flex gap spacing', () => {
  const body = ruleBody(/\.result-link\s*/, '.result-link');
  assert.ok(/display:\s*inline-block/.test(body),
    'body: ' + body.trim());
});

ok('.missing-targets and .name-results share a flex rule with gap and margin', () => {
  const body = ruleBody(/\.missing-targets\s*,\s*\.name-results\s*/,
    '.missing-targets, .name-results');
  assert.ok(/gap:\s*\d/.test(body), 'body: ' + body.trim());
  assert.ok(/margin:\s*\d/.test(body), 'body: ' + body.trim());
});

ok('.site-result-links is a wrapping flex row that the links sit in', () => {
  const body = ruleBody(/\.site-result-links\s*/, '.site-result-links');
  assert.ok(/display:\s*flex/.test(body), 'body: ' + body.trim());
  assert.ok(/gap:\s*\d/.test(body), 'body: ' + body.trim());
});

ok('the stylesheet stays brace-balanced outside comments', () => {
  assert.strictEqual(
    cssNoComments.split('{').length, cssNoComments.split('}').length,
    'every { closed — the spacing rules must not break the sheet');
});

ok('the markup emits exactly the classes the rules style', () => {
  const world = fs.readFileSync(path.join(STATIC, 'js', 'world.js'), 'utf8');
  const maps = fs.readFileSync(path.join(STATIC, 'js', 'maps.js'), 'utf8');
  assert.ok(world.indexOf('name-results') !== -1, 'world.js renders .name-results');
  assert.ok(world.indexOf('missing-targets') !== -1, 'world.js renders .missing-targets');
  assert.ok(maps.indexOf('result-link') !== -1, 'maps.js renders .result-link');
  assert.ok(maps.indexOf('site-result-links') !== -1, 'maps.js renders .site-result-links');
});

if (failed) { console.log(`${failed} css-spacing test(s) failed`); process.exit(1); }
console.log('all css-spacing tests passed');
