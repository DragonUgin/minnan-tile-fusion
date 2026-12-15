/* 闽南纹样基件：燕尾脊、花砖窗、四瓣花。全部为内联 SVG，无外部资源。 */

export function rosette(size = 240, ink = "#f8ebcf", accent = "#b5442e", deep = "#1e6e6a") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 200 200");
  svg.setAttribute("class", "rosette");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "花砖四瓣花纹样");
  svg.innerHTML = `
    <defs>
      <pattern id="rz-lattice" width="20" height="20" patternUnits="userSpaceOnUse">
        <path d="M0 10L10 0L20 10L10 20Z" fill="none" stroke="${ink}" stroke-width="1" opacity=".5"/>
      </pattern>
    </defs>
    <rect x="2" y="2" width="196" height="196" fill="${deep}" stroke="${ink}" stroke-width="4"/>
    <rect x="14" y="14" width="172" height="172" fill="url(#rz-lattice)" stroke="${ink}" stroke-width="2"/>
    <g transform="translate(100 100)">
      <circle r="70" fill="${accent}" stroke="${ink}" stroke-width="3"/>
      <circle r="52" fill="${deep}" stroke="${ink}" stroke-width="2"/>
      ${[0, 90, 180, 270].map((angle) => `<ellipse rx="16" ry="44" transform="rotate(${angle})" fill="${ink}" stroke="${accent}" stroke-width="2"/>`).join("")}
      <circle r="14" fill="${accent}" stroke="${ink}" stroke-width="2"/>
      <circle r="5" fill="${ink}"/>
    </g>
    ${[0, 1].map((row) => [0, 1].map((col) => `<g transform="translate(${28 + col * 144} ${28 + row * 144})"><circle r="9" fill="${ink}" stroke="${accent}" stroke-width="2"/></g>`).join("")).join("")}
  `;
  return svg;
}

/** 品牌用的小花砖印记。 */
export function brandMark() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 40 40");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = `
    <rect x="2" y="2" width="36" height="36" fill="#1e6e6a" stroke="#2a211b" stroke-width="2.5"/>
    <g transform="translate(20 20)">
      <circle r="13" fill="#e0a23a" stroke="#2a211b" stroke-width="1.6"/>
      <ellipse rx="4" ry="11" fill="#b5442e" stroke="#2a211b" stroke-width="1.2"/>
      <ellipse rx="4" ry="11" transform="rotate(90)" fill="#b5442e" stroke="#2a211b" stroke-width="1.2"/>
      <circle r="3" fill="#f3ead8" stroke="#2a211b"/>
    </g>`;
  return svg;
}

/** 燕尾脊屋顶线，用于页首装饰。 */
export function ridge(width = "100%", height = 34) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 600 40");
  svg.setAttribute("width", width);
  svg.setAttribute("height", String(height));
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  svg.style.display = "block";
  svg.innerHTML = `
    <path d="M0 40 L0 26 Q60 26 110 8 Q120 2 128 8 Q160 30 300 30 Q440 30 472 8 Q480 2 490 8 Q540 26 600 26 L600 40Z" fill="#b5442e" stroke="#2a211b" stroke-width="3"/>
    <path d="M0 26 Q60 26 110 8 M490 8 Q540 26 600 26" fill="none" stroke="#e0a23a" stroke-width="3"/>
    <path d="M60 40 Q300 18 540 40" fill="none" stroke="#2a211b" stroke-width="2" stroke-dasharray="6 5"/>`;
  return svg;
}

/** 花砖纹理占位块（无参考图时使用）。 */
export function tilePlaceholder(code) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.setAttribute("class", "placeholder");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `纹样 ${code || ""} 暂无基准图`);
  svg.innerHTML = `
    <rect width="100" height="100" fill="#dccfb2"/>
    <path d="M50 8 L92 50 L50 92 L8 50Z" fill="#eadfc8" stroke="#5a4a3d" stroke-width="2"/>
    <path d="M50 26 L74 50 L50 74 L26 50Z" fill="none" stroke="#b5442e" stroke-width="2"/>
    <circle cx="50" cy="50" r="7" fill="#1e6e6a"/>
    <text x="50" y="97" text-anchor="middle" font-size="9" fill="#5a4a3d" font-family="Georgia,serif">${code || ""}</text>`;
  return svg;
}
