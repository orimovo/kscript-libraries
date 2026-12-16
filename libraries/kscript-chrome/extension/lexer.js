// Keep multiline state across GitHub rows. Offsets match DOM UTF-16 indices.
function scanner(rules) {
  const keywords = new Set(rules.keywords);
  const types = new Set(rules.types);
  const token = /\/\/[^\n]*|\/\*|`{3}|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?|@\w+|\b(?:[A-Z]{3}\d+(?:\.\d+)?|(?:\d+(?:\.\d+)?(?:ms|s|m|h|d|w))+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\b|[a-zA-Z_]\w*|->|\?\.|\.\.=?|[!+*\/%=<>?&|-]/g;
  let end;
  return function scan(text, paint) {
    token.lastIndex = 0;
    while (token.lastIndex < text.length) {
      if (end) {
        const start = token.lastIndex;
        const close = text.indexOf(end, start);
        token.lastIndex = close < 0 ? text.length : close + end.length;
        paint(end === "*/" ? "comment" : "string", start, token.lastIndex);
        if (close < 0) return;
        end = null;
        continue;
      }
      const match = token.exec(text);
      if (!match) return;
      const [word] = match;
      let kind;
      if (word === "/*" || word === "```") {
        end = word === "/*" ? "*/" : word;
        kind = end === "*/" ? "comment" : "string";
      } else if (word.startsWith("//")) kind = "comment";
      else if (/^["']/.test(word)) kind = "string";
      else if (keywords.has(word)) kind = "keyword";
      else if (rules.literals.includes(word) || /^(@|\d|[A-Z]{3}\d)/.test(word)) kind = "literal";
      else if (types.has(word) || /^[A-Z]/.test(word)) kind = "type";
      else if (!/^\w/.test(word)) kind = "operator";
      else if (/^\s*\(/.test(text.slice(token.lastIndex, token.lastIndex + 80))) kind = "call";
      if (kind) paint(kind, match.index, token.lastIndex);
    }
  };
}
