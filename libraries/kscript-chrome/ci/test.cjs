const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const scan = vm.runInNewContext(fs.readFileSync("extension/lexer.js", "utf8") + "\nscanner(rules)", { rules: require("../extension/syntax.json") });
function tokens(text) {
  const result = [];
  scan(text, (kind, start, end) => result.push([kind, text.slice(start, end)]));
  return result;
}
assert.deepEqual(tokens("export fn cost(n: int)"), [
  ["keyword", "export"], ["keyword", "fn"], ["call", "cost"], ["type", "int"]
]);
assert.deepEqual(tokens("GBP12.50 1h30m 1e-3 @name true").map(t => t[1]),
  ["GBP12.50", "1h30m", "1e-3", "@name", "true"]);
assert.deepEqual(tokens('"//" ->trim() // echo'), [
  ["string", '"//"'], ["operator", "->"], ["call", "trim"], ["comment", "// echo"]
]);
tokens("/*");
assert.deepEqual(tokens("echo */ return"), [["comment", "echo */"], ["keyword", "return"]]);
tokens("```html");
assert.deepEqual(tokens("<script>echo</script>"), [["string", "<script>echo</script>"]]);
assert.deepEqual(tokens("```"), [["string", "```"]]);
