(() => {
  const STORAGE_KEY = "it_repair_theme";
  let busy = false;

  const currentTheme = () =>
    document.body.classList.contains("lg-dark") ? "dark" : "light";

  function applyTheme(theme) {
    document.body.classList.toggle("lg-dark", theme === "dark");
    document.body.classList.toggle("lg-light", theme !== "dark");
    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
      btn.setAttribute("aria-pressed", theme === "dark" ? "true" : "false");
      btn.setAttribute(
        "title",
        theme === "dark" ? "สลับเป็นโหมดกลางวัน (Sun)" : "สลับเป็นโหมดกลางคืน (Moon)"
      );
    });
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch (_) {}
    window.dispatchEvent(new CustomEvent("lg:themechange", { detail: { theme } }));
  }

  function buildMeltOverlay(targetTheme) {
    const existing = document.getElementById("lg-melt-overlay");
    if (existing) existing.remove();

    const isDark = targetTheme === "dark";
    const g1 = isDark ? "rgba(15, 23, 42, 0.94)" : "rgba(224, 242, 254, 0.94)";
    const g2 = isDark ? "rgba(49, 46, 129, 0.88)" : "rgba(186, 230, 253, 0.88)";
    const g3 = isDark ? "rgba(14, 165, 233, 0.72)" : "rgba(253, 224, 71, 0.68)";
    const rim = isDark ? "rgba(125, 211, 252, 0.75)" : "rgba(255, 255, 255, 0.92)";

    const wrap = document.createElement("div");
    wrap.id = "lg-melt-overlay";
    wrap.className = `lg-melt-overlay ${isDark ? "to-dark" : "to-light"}`;
    wrap.innerHTML = `
      <svg class="lg-melt-sheet" viewBox="0 0 1440 1200" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id="lgMeltGrad" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="${g1}"/>
            <stop offset="58%" stop-color="${g2}"/>
            <stop offset="100%" stop-color="${g3}"/>
          </linearGradient>
        </defs>
        <path fill="url(#lgMeltGrad)" d="
          M0,0 L1440,0 L1440,860
          C1350,960 1290,1140 1200,1040
          C1110,940 1050,820 960,960
          C870,1100 790,1190 700,1030
          C610,870 530,900 450,1070
          C370,1210 270,1130 190,970
          C115,820 55,950 0,900 Z
        "/>
        <path fill="none" stroke="${rim}" stroke-width="5" opacity="0.85" d="
          M0,900
          C55,950 115,820 190,970
          C270,1130 370,1210 450,1070
          C530,900 610,870 700,1030
          C790,1190 870,1100 960,960
          C1050,820 1110,940 1200,1040
          C1290,1140 1350,960 1440,860
        "/>
      </svg>
    `;
    document.body.appendChild(wrap);
    return wrap;
  }

  function triggerMelt(targetTheme, triggerEl) {
    if (busy) return;
    busy = true;

    const reduceMotion =
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduceMotion) {
      applyTheme(targetTheme);
      busy = false;
      return;
    }

    // 1) Radiant liquid ripple from the Sun/Moon toggle
    if (triggerEl) {
      const rect = triggerEl.getBoundingClientRect();
      const ripple = document.createElement("div");
      ripple.className = `lg-melt-ripple ${targetTheme === "dark" ? "to-dark" : "to-light"}`;
      ripple.style.left = `${rect.left + rect.width / 2}px`;
      ripple.style.top = `${rect.top + rect.height / 2}px`;
      document.body.appendChild(ripple);
      setTimeout(() => ripple.remove(), 860);
    }

    // 2) Molten liquid glass wave pouring down across the viewport
    const overlay = buildMeltOverlay(targetTheme);
    document.body.classList.add("lg-melting");

    requestAnimationFrame(() => {
      overlay.classList.add("active");
    });

    // Switch theme right as the molten curtain covers the viewport
    setTimeout(() => {
      applyTheme(targetTheme);
    }, 340);

    setTimeout(() => {
      document.body.classList.remove("lg-melting");
      overlay.remove();
      busy = false;
    }, 950);
  }

  function initToggleMarkup(btn) {
    btn.classList.add("theme-toggle");
    btn.type = "button";
    btn.setAttribute("aria-label", "สลับโหมดกลางวัน/กลางคืน");
    btn.innerHTML = `
      <span class="track-dec" aria-hidden="true">
        <span class="dec-stars">✦·✧</span>
        <span class="dec-glow">☀</span>
      </span>
      <span class="toggle-knob" aria-hidden="true">
        <svg class="icon-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
          <circle cx="12" cy="12" r="4.5" fill="currentColor" opacity="0.25"/>
          <circle cx="12" cy="12" r="4.5"/>
          <path d="M12 2.5v2.2M12 19.3v2.2M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6"/>
        </svg>
        <svg class="icon-moon" viewBox="0 0 24 24" fill="currentColor">
          <path d="M20.2 14.6A8.5 8.5 0 0 1 9.4 3.8a.6.6 0 0 0-.77-.72A9.5 9.5 0 1 0 20.92 15.37a.6.6 0 0 0-.72-.77Z"/>
        </svg>
      </span>
    `;
    btn.addEventListener("click", () => {
      const next = currentTheme() === "dark" ? "light" : "dark";
      triggerMelt(next, btn);
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    const saved = (() => {
      try {
        return localStorage.getItem(STORAGE_KEY);
      } catch (_) {
        return null;
      }
    })();
    if (saved === "dark" || saved === "light") {
      applyTheme(saved);
    } else {
      applyTheme(currentTheme());
    }
    document.querySelectorAll("[data-theme-toggle]").forEach(initToggleMarkup);
  });
})();
