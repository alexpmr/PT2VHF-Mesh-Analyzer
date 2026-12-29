"""Regression tests for typed emoticons in the message composer."""

from pathlib import Path
import shutil
import subprocess
import unittest


UI_PATH = Path(__file__).resolve().parents[1] / "mesh_analyzer" / "ui.html"


@unittest.skipUnless(shutil.which("node"), "Node.js is required")
class MessageEmoticonTests(unittest.TestCase):
    def test_conversion_preserves_cursor_links_and_byte_limit(self):
        ui = UI_PATH.read_text(encoding="utf-8")
        functions = ui[ui.index("const messageBytes="):ui.index("const emojiList=")]
        listeners = ui[ui.index("// Atualiza o texto antes dos ouvintes"):
                       ui.index("function chooseReply(")]
        script = """
const assert = require('node:assert/strict');
const listeners = [];
const field = {
  addEventListener(type, handler, capture = false) {
    assert.equal(type, 'input');
    listeners.push({handler, capture});
  },
  setRangeText(replacement, start, end, selectionMode) {
    assert.equal(selectionMode, 'end');
    this.value = this.value.slice(0, start) + replacement + this.value.slice(end);
    this.selectionStart = this.selectionEnd = start + replacement.length;
  },
};
const count = {classList: {toggle(name, active) { count.overlimit = active; }}};
const currentChat = 'channel:0', nodes = [], t = x => x;
const isMeshcore = () => false, radioIsMeshcore = () => false, activeRadioSource = () => null;
const $ = id => ({messageText: field, messageByteCount: count})[id];
""" + functions + listeners + """
function input(text, cursor = text.length, options = {}) {
  field.value = text;
  field.selectionStart = field.selectionEnd = cursor;
  const event = {currentTarget: field, inputType: 'insertText', ...options};
  for (const listener of listeners.filter(item => item.capture)) listener.handler(event);
  for (const listener of listeners.filter(item => !item.capture)) listener.handler(event);
  return field.value;
}

assert.equal(input(':)'), '🙂');
assert.equal(count.textContent, '4/220 bytes');
assert.equal(input('Olá :('), 'Olá 🙁');
assert.equal(input('Olá :) Tudo bem?', 6), 'Olá 🙂 Tudo bem?');
assert.equal(field.selectionStart, 'Olá 🙂'.length);
assert.equal(input('Oi\\n;-)'), 'Oi\\n😉');
assert.equal(input(':-D'), '😄');
assert.equal(input('<3'), '❤️');
assert.equal(count.textContent, '6/220 bytes');
assert.equal(input('https://example.com/;)'), 'https://example.com/;)');
assert.equal(input('abc:)'), 'abc:)');
assert.equal(input(' :)abc', 3), ' :)abc');
assert.equal(input(':)', 2, {isComposing: true}), ':)');
assert.equal(input(':)', 2, {inputType: 'insertFromPaste'}), ':)');
assert.equal(input('a'.repeat(216) + ' :)'), 'a'.repeat(216) + ' 🙂');
assert.equal(count.textContent, '221/220 bytes · 2 mensagens');
assert.equal(count.overlimit, false);
input('a'.repeat(2000));
assert.equal(count.overlimit, true);
"""
        result = subprocess.run(
            ["node", "-"], input=script, text=True, encoding="utf-8",
            capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
