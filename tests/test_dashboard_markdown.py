"""Markdown formatting and untrusted transcript text stay separate from HTML."""
import shutil
import subprocess
import unittest
from pathlib import Path

class MarkdownRendering(unittest.TestCase):
    def test_formatting_and_untrusted_content(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable')
        script = r'''
const assert=require('node:assert/strict');
const {markdownHTML:md,inputSegments}=require('./coordinator/dashboard_assets/markdown.js');
assert.equal(inputSegments('Instructions\n{"operator_scope":"# Goal\\nBuild it","tasks":[{"id":"task-1"}]}')[1].value.tasks[0].id,'task-1');
assert.equal(inputSegments('```json\n{"state":"working"}\n```')[0].value.state,'working');
assert.equal(inputSegments('{bad json}')[0].kind,'markdown');
assert.equal(inputSegments('[1,2]')[0].value.length,2);
assert.match(md('# Spec\n\n**bold** and `code`'), /<h1>Spec<\/h1>/);
assert.match(md('**bold**'), /<strong>bold<\/strong>/);
assert.match(md('- first\n  - nested\n- second'), /<ul>.*<ul>.*nested/s);
assert.match(md('- [x] Done'), /type="checkbox" disabled checked/);
assert.match(md('| Item | State |\n| --- | --- |\n| UI | Done |'), /<th>Item<\/th>.*<td>Done<\/td>/s);
assert.match(md('```js\n<script>alert(1)</script>\n```'), /<pre><code>&lt;script&gt;/);
assert.doesNotMatch(md('<img src=x onerror=alert(1)>'), /<img/);
assert.doesNotMatch(md('[bad](javascript:alert) [bad](data:text/html,payload)'), /href=/);
assert.match(md('[docs](https://example.com)'), /rel="noopener noreferrer"/);
assert.match(md('> quote'), /<blockquote><p>quote/);
assert.match(md('1. first\n2. second'), /<ol start="1">/);
'''
        subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[1], check=True)
