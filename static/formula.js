/* Typeset only marked expressions. No script or font requests on ordinary pages. */
(function () {
  "use strict";
  const source = new URL("vendor/mathjax/tex-svg-full.js", document.currentScript.src);
  let pending;
  function engine() {
    if (pending) return pending;
    pending = new Promise((resolve, reject) => {
      window.MathJax = {
        startup: { typeset: false },
        options: { enableMenu: false },
        tex: {
          packages: ["base", "ams", "newcommand", "boldsymbol", "mathtools", "cancel", "mhchem", "color", "textmacros"],
          formatError: (_, error) => { throw error; }
        },
        svg: { fontCache: "local" }
      };
      const script = document.createElement("script");
      script.src = source.href;
      script.onerror = () => reject(new Error("MathJax unavailable"));
      script.onload = () => {
        if (!window.MathJax.startup.promise) return reject(new Error("MathJax unavailable"));
        window.MathJax.startup.promise.then(() => resolve(window.MathJax), reject);
      };
      document.head.append(script);
    });
    return pending;
  }
  async function render(tex, display) {
    const math = await engine();
    return math.tex2svg(tex, {display:display});
  }
  window.renderJournalFormula = render;
  const formulas = document.querySelectorAll(".prose .formula");
  if (!formulas.length) return;
  Promise.all(Array.from(formulas, async node => {
    const tex = node.textContent;
    try {
      const math = await render(tex, node.classList.contains("formula-block"));
      node.replaceChildren(math);
      node.title = tex;
    } catch (_) {
      node.classList.add("formula-error");
    }
  })).then(() => window.dispatchEvent(new Event("resize")));
})();
