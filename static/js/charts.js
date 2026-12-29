(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const DEFAULT_PALETTE = [
    "#f59e0b", "#0ea5e9", "#2563eb", "#9333ea",
    "#c026d3", "#ea580c", "#10b981", "#f43f5e",
  ];

  let tooltipEl = null;

  function ensureTooltip() {
    if (!tooltipEl) {
      tooltipEl = document.createElement("div");
      tooltipEl.className = "chart-tooltip";
      document.body.appendChild(tooltipEl);
    }
    return tooltipEl;
  }

  function showTip(ev, text) {
    const tip = ensureTooltip();
    tip.textContent = text;
    tip.style.left = (ev.clientX + 12) + "px";
    tip.style.top = (ev.clientY - 28) + "px";
    tip.classList.add("visible");
  }

  function hideTip() {
    if (tooltipEl) tooltipEl.classList.remove("visible");
  }

  function svgEl(tag, attrs) {
    const el = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach(function (k) {
      el.setAttribute(k, String(attrs[k]));
    });
    return el;
  }

  function polarToCartesian(cx, cy, r, angleDeg) {
    const rad = (angleDeg - 90) * Math.PI / 180;
    return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
  }

  function arcPath(cx, cy, rOuter, rInner, startAngle, endAngle) {
    const p1 = polarToCartesian(cx, cy, rOuter, endAngle);
    const p2 = polarToCartesian(cx, cy, rOuter, startAngle);
    const p3 = polarToCartesian(cx, cy, rInner, startAngle);
    const p4 = polarToCartesian(cx, cy, rInner, endAngle);
    const largeArc = endAngle - startAngle > 180 ? 1 : 0;
    return [
      "M", p1.x.toFixed(2), p1.y.toFixed(2),
      "A", rOuter, rOuter, 0, largeArc, 0, p2.x.toFixed(2), p2.y.toFixed(2),
      "L", p3.x.toFixed(2), p3.y.toFixed(2),
      "A", rInner, rInner, 0, largeArc, 1, p4.x.toFixed(2), p4.y.toFixed(2),
      "Z",
    ].join(" ");
  }

  function renderDoughnut(container, dataObj) {
    container.innerHTML = "";
    const entries = Object.keys(dataObj || {}).map(function (k, idx) {
      return { label: k, value: Number(dataObj[k]) || 0, color: DEFAULT_PALETTE[idx % DEFAULT_PALETTE.length] };
    });
    const total = entries.reduce(function (acc, item) { return acc + item.value; }, 0);

    if (total === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "ยังไม่มีข้อมูลสำหรับแสดงกราฟ";
      container.appendChild(empty);
      return;
    }

    const svg = svgEl("svg", { viewBox: "0 0 240 240", class: "chart-svg chart-svg-doughnut" });
    const cx = 120, cy = 120, rOuter = 100, rInner = 64;
    let angle = 0;

    entries.forEach(function (item) {
      if (item.value <= 0) return;
      const sweep = (item.value / total) * 360;
      const endAngle = angle + Math.min(sweep, 359.99);
      const path = svgEl("path", {
        d: arcPath(cx, cy, rOuter, rInner, angle, endAngle),
        fill: item.color,
        stroke: "#ffffff",
        "stroke-width": 1.5,
      });
      path.style.cursor = "pointer";
      const pct = ((item.value / total) * 100).toFixed(1);
      path.addEventListener("mousemove", function (ev) {
        showTip(ev, item.label + ": " + item.value + " รายการ (" + pct + "%)");
      });
      path.addEventListener("mouseleave", hideTip);
      svg.appendChild(path);
      angle += sweep;
    });

    const totalText = svgEl("text", {
      x: cx, y: cy - 2, "text-anchor": "middle",
      fill: "#1e293b", "font-size": "28", "font-weight": "700",
    });
    totalText.textContent = String(total);
    svg.appendChild(totalText);

    const subText = svgEl("text", {
      x: cx, y: cy + 20, "text-anchor": "middle",
      fill: "#64748b", "font-size": "12", "font-weight": "500",
    });
    subText.textContent = "รายการทั้งหมด";
    svg.appendChild(subText);

    container.appendChild(svg);

    const legend = document.createElement("div");
    legend.className = "chart-legend";
    entries.forEach(function (item) {
      const span = document.createElement("span");
      span.className = "chart-legend-item";
      const sw = document.createElement("span");
      sw.className = "chart-legend-swatch";
      sw.style.background = item.color;
      span.appendChild(sw);
      span.appendChild(document.createTextNode(item.label + " (" + item.value + ")"));
      legend.appendChild(span);
    });
    container.appendChild(legend);
  }

  function renderBar(container, dataObj, barColor) {
    container.innerHTML = "";
    const keys = Object.keys(dataObj || {});
    const values = keys.map(function (k) { return Number(dataObj[k]) || 0; });

    if (keys.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "ยังไม่มีข้อมูลสำหรับแสดงกราฟ";
      container.appendChild(empty);
      return;
    }

    const maxVal = Math.max(1, Math.max.apply(null, values));
    const width = Math.max(520, keys.length * 76);
    const height = 240;
    const padL = 42, padR = 20, padT = 24, padB = 56;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    const svg = svgEl("svg", { viewBox: "0 0 " + width + " " + height, class: "chart-svg" });

    // Horizontal gridlines
    const steps = 4;
    for (let i = 0; i <= steps; i++) {
      const y = padT + (plotH * i) / steps;
      const val = Math.round(maxVal * (1 - i / steps));
      svg.appendChild(svgEl("line", {
        x1: padL, y1: y, x2: width - padR, y2: y,
        stroke: "#e2e8f0", "stroke-dasharray": i === steps ? "" : "3,3",
      }));
      const lbl = svgEl("text", {
        x: padL - 8, y: y + 4, "text-anchor": "end",
        fill: "#94a3b8", "font-size": "11",
      });
      lbl.textContent = String(val);
      svg.appendChild(lbl);
    }

    const slotW = plotW / keys.length;
    const barW = Math.min(44, Math.max(18, slotW * 0.52));

    keys.forEach(function (label, idx) {
      const v = values[idx];
      const barH = (v / maxVal) * plotH;
      const x = padL + idx * slotW + (slotW - barW) / 2;
      const y = padT + plotH - barH;

      const rect = svgEl("rect", {
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: barW.toFixed(1),
        height: Math.max(2, barH).toFixed(1),
        rx: 7,
        fill: barColor || "#0ea5e9",
      });
      rect.style.cursor = "pointer";
      rect.addEventListener("mousemove", function (ev) {
        showTip(ev, label + ": " + v.toLocaleString("th-TH"));
      });
      rect.addEventListener("mouseleave", hideTip);
      svg.appendChild(rect);

      if (v > 0) {
        const valLbl = svgEl("text", {
          x: (x + barW / 2).toFixed(1),
          y: Math.max(14, y - 6).toFixed(1),
          "text-anchor": "middle",
          fill: "#334155",
          "font-size": "11",
          "font-weight": "600",
        });
        valLbl.textContent = v % 1 === 0 ? String(v) : v.toLocaleString("th-TH");
        svg.appendChild(valLbl);
      }

      const shortLabel = label.length > 13 ? label.slice(0, 12) + "…" : label;
      const xLbl = svgEl("text", {
        x: (x + barW / 2).toFixed(1),
        y: height - 26,
        "text-anchor": "middle",
        fill: "#64748b",
        "font-size": "11",
      });
      xLbl.textContent = shortLabel;
      svg.appendChild(xLbl);
    });

    container.appendChild(svg);
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-chart]").forEach(function (el) {
      const kind = el.getAttribute("data-chart");
      const sourceId = el.getAttribute("data-source-id");
      const key = el.getAttribute("data-source-key");
      const color = el.getAttribute("data-color");
      const scriptEl = sourceId ? document.getElementById(sourceId) : null;
      if (!scriptEl) return;
      try {
        const parsed = JSON.parse(scriptEl.textContent || "{}");
        const dataset = key ? parsed[key] : parsed;
        if (kind === "doughnut") renderDoughnut(el, dataset);
        else if (kind === "bar") renderBar(el, dataset, color);
      } catch (_err) {
        // Ignore malformed JSON gracefully
      }
    });
  });
})();
