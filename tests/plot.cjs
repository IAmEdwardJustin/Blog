const assert = require("node:assert/strict");
global.window = {};
global.document = {querySelectorAll: () => []};
require("../static/plot.js");
const {compile, read} = window.JournalPlot;
assert.equal(compile("-2^2+2x+sin(pi/2)")(2, 1), 1);
assert.equal(compile("2^3^2")(0, 1), 512);
assert.equal(read("a: 3\na*x").lines[0].f(2, 3), 6);
for (const s of ["", "x+", "foo(x)", "range: 3 2 1 4\nx", "a:\nx", "x\nx\nx\nx\nx"])
  assert.throws(() => read(s));
