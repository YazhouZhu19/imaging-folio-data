// Isolated worker for integrity_js_probe.py. The launcher supplies a verified
// TypeScript parser and enforces OS-level denial of I/O and process creation.
"use strict";
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require(process.argv[1]);
const K = ts.SyntaxKind;
const names = (words) => new Set(words.split(" "));
const forbidden = names(
  "Math eval arguments require process module exports globalThis global constructor __proto__ prototype Function",
);
const math = names(
  "abs acos acosh asin asinh atan atan2 atanh cbrt ceil clz32 cos cosh exp expm1 floor fround hypot imul log log10 log1p log2 max min pow round sign sin sinh sqrt tan tanh trunc",
);
const constants = names("E LN10 LN2 LOG10E LOG2E PI SQRT1_2 SQRT2");
const operators = names("+ - / * % ** > >= < <= == === != !== && || & | ^ << >> >>>");
const update = names("= += -= *= /= %= **=");

function identifier(node) {
  return (
    node &&
    ts.isIdentifier(node) &&
    /^[a-zA-Z_][a-zA-Z0-9_]{0,63}$/.test(node.text) &&
    !forbidden.has(node.text) &&
    node.getText() === node.text
  );
}

// Accept only scalar expressions and local state. In particular there are no
// imports, host references, loops, object literals, computed keys or callbacks.
function scalarFunction(node) {
  if (
    !(
      ts.isFunctionDeclaration(node) ||
      ts.isFunctionExpression(node) ||
      ts.isArrowFunction(node) ||
      ts.isMethodDeclaration(node)
    )
  )
    return null;
  if (
    !node.body ||
    node.asteriskToken ||
    node.end - node.pos > 8192 ||
    node.modifiers?.some((m) => ![K.ExportKeyword, K.DefaultKeyword].includes(m.kind))
  )
    return null;
  const name = node.name ?? node.parent?.name;
  if (!identifier(name) || !node.parameters.length || node.parameters.length > 8) return null;
  const local = new Set(),
    params = new Set();
  let referenced = false,
    arithmetic = false,
    returned = false;
  function expr(n) {
    if (ts.isNumericLiteral(n)) return Number.isFinite(Number(n.text));
    if (n.kind === K.TrueKeyword || n.kind === K.FalseKeyword) return true;
    if (ts.isIdentifier(n)) {
      if (params.has(n.text)) referenced = true;
      return identifier(n) && local.has(n.text);
    }
    if (ts.isParenthesizedExpression(n)) return expr(n.expression);
    if (ts.isConditionalExpression(n)) return expr(n.condition) && expr(n.whenTrue) && expr(n.whenFalse);
    if (ts.isPrefixUnaryExpression(n)) {
      arithmetic = true;
      return (
        [K.PlusToken, K.MinusToken, K.ExclamationToken, K.TildeToken].includes(n.operator) && expr(n.operand)
      );
    }
    if (ts.isBinaryExpression(n)) {
      arithmetic = true;
      return operators.has(n.operatorToken.getText()) && expr(n.left) && expr(n.right);
    }
    if (ts.isPropertyAccessExpression(n))
      return n.expression.getText() === "Math" && constants.has(n.name.getText()) && !n.questionDotToken;
    if (ts.isCallExpression(n)) {
      const target = n.expression;
      arithmetic = true;
      return (
        ts.isPropertyAccessExpression(target) &&
        target.expression.getText() === "Math" &&
        !target.questionDotToken &&
        !n.questionDotToken &&
        math.has(target.name.getText()) &&
        n.arguments.every(expr)
      );
    }
    return false;
  }
  function declare(d) {
    if (
      !identifier(d.name) ||
      local.has(d.name.text) ||
      d.name.text === name.text ||
      d.dotDotDotToken ||
      (d.initializer && !expr(d.initializer))
    )
      return false;
    local.add(d.name.text);
    return true;
  }
  function stmt(s) {
    if (ts.isBlock(s)) return s.statements.every(stmt);
    if (ts.isVariableStatement(s)) return s.declarationList.declarations.every(declare);
    if (ts.isReturnStatement(s)) {
      returned = true;
      return s.expression && expr(s.expression);
    }
    if (ts.isIfStatement(s))
      return expr(s.expression) && stmt(s.thenStatement) && (!s.elseStatement || stmt(s.elseStatement));
    if (ts.isExpressionStatement(s)) {
      const x = s.expression;
      return (
        ts.isBinaryExpression(x) &&
        identifier(x.left) &&
        local.has(x.left.text) &&
        update.has(x.operatorToken.getText()) &&
        expr(x.right)
      );
    }
    return false;
  }
  for (const p of node.parameters) {
    if (!declare(p)) return null;
    params.add(p.name.text);
  }
  if (ts.isBlock(node.body) ? !stmt(node.body) || !returned : !expr(node.body)) return null;
  if (!referenced || !arithmetic) return null;
  // Reconstruct only the checked declaration. No enclosing module or free
  // context is evaluated. The body and scalar arguments retain original syntax.
  const argList = node.parameters.map((p) => p.getText()).join(",");
  const body = node.body.getText();
  const source = ts.isArrowFunction(node) ? "(" + argList + ")=>" + body : "function(" + argList + ")" + body;
  const line = node.getSourceFile().getLineAndCharacterOfPosition(node.getStart()).line + 1;
  return { source, fn: name.text, line, count: node.parameters.length };
}

function inspect(text) {
  // V8 compilation checks syntax. Do not link a module or run the file.
  const checked = { parsed: 1, tried: 0 };
  try {
    new vm.Script(text);
  } catch {
    try {
      new vm.SourceTextModule(text);
    } catch {
      // JSX embedded in .js files is syntax-checked only, never transpiled.
      const jsx = ts.createSourceFile("input.jsx", text, ts.ScriptTarget.Latest, false, ts.ScriptKind.JSX);
      if (!jsx.parseDiagnostics.length && jsx.transformFlags & ts.TransformFlags.ContainsJsx) return checked;
      return { parsed: 0, tried: 0 };
    }
  }
  // Avoid reporting logic from minified libraries in application bundles.
  const lines = text.split("\n");
  if (text.length / lines.length > 240 || lines.some((row) => row.length > 16000)) return checked;
  const file = ts.createSourceFile("input.js", text, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
  if (file.parseDiagnostics.length) return checked;
  const stack = [file],
    eligible = [];
  while (stack.length) {
    const n = stack.pop();
    ts.forEachChild(n, (child) => {
      stack.push(child);
    });
    const probe = scalarFunction(n);
    if (probe) eligible.push(probe);
  }
  const useful =
    /pixel|intensity|image|coord|volum|attenuat|radi|window|scale|dist|norm|prob|score|color|clamp|contrast|threshold/i;
  eligible.sort((a, b) => Number(useful.test(b.fn)) - Number(useful.test(a.fn)) || a.line - b.line);
  for (const { source, fn, line, count } of eligible) {
    const args = [3, 4, 5, 6, 7, 8, 9, 10].slice(0, count);
    Object.assign(checked, { fn, line, args, tried: checked.tried + 1 });
    try {
      const script = new vm.Script('"use strict";(' + source + ")(" + args.join(",") + ")");
      const result = script.runInNewContext(Object.create(null), {
        timeout: 50,
        contextCodeGeneration: { strings: false, wasm: false },
      });
      if (Number.isFinite(result) || typeof result === "boolean") return { ...checked, result };
    } catch {
      /* No exception text or source leaves the sandbox. */
    }
  }
  return checked;
}

if (process.argv[2] !== "--macos-isolated-probe") throw Error("Run using the isolated launcher");
const results = JSON.parse(fs.readFileSync(0, "utf8")).map((text) => {
  try {
    return inspect(text);
  } catch {
    return { parsed: 0, tried: 0 };
  }
});
process.stdout.write(JSON.stringify(results));
